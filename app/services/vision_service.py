import base64
import json
import logging
import re
from datetime import datetime, timezone

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.models import MealLog, User
from app.schemas.coaching import VisionMealAnalysis
from app.services.nutrition_math import resolve_user_local_date

logger = logging.getLogger(__name__)

# Prioritized for the user's active Google AI Studio Free Tier rate-limit table:
# - Gemini 3.1 / 3.5 Flash Lite (15 RPM, 500 RPD)
# - Gemini 2.5 Flash Lite (10 RPM, 20 RPD)
# - Gemini 3 / 3.6 / 3.8 Flash (5 RPM, 20 RPD)
GEMINI_MODELS = [
    "gemini-2.5-flash",
    "gemini-2.0-flash",
    "gemini-2.5-flash-lite",
    "gemini-3.1-flash-lite-preview",
    "gemini-3.1-flash-lite",
    "gemini-3.5-flash-lite-preview",
    "gemini-3.5-flash-lite",
    "gemini-3-flash-preview",
    "gemini-3.0-flash",
    "gemini-3.6-flash",
    "gemini-3.8-flash",
    "gemma-4-31b-it",
    "gemma-4-26b-it",
]

MODELS_LIST_URL = "https://generativelanguage.googleapis.com/v1beta/models"
GEMINI_URL_TEMPLATE = (
    "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
)
GEMINI_URL = GEMINI_URL_TEMPLATE.format(model=GEMINI_MODELS[0])

_discovered_models: list[str] | None = None

PROMPT = (
    "You are a nutritionist for a Singapore-based user. Analyse the meal photo (Asian hawker "
    "food such as chicken rice, laksa, char kway teow, nasi lemak, roti prata, kaya toast, "
    "yong tau foo, sliced fish soup, as well as Western meals). Estimate portion sizes "
    "realistically. Respond ONLY with valid JSON having keys: "
    "description (str), meal_type (breakfast|lunch|dinner|snack), calories (int), protein_g, "
    "carbs_g, fat_g (numbers), confidence_score (0-1), ai_feedback (short coaching tip)."
)

TEXT_PROMPT = (
    "You are a nutritionist for a Singapore-based user. Estimate the nutrition of the meal the "
    "user describes (Asian hawker food or Western meals), with realistic portion sizes. Respond "
    "ONLY with valid JSON having keys: description (str), meal_type (breakfast|lunch|dinner|snack), "
    "calories (int), protein_g, carbs_g, fat_g (numbers), confidence_score (0-1), ai_feedback "
    "(short coaching tip). Meal description: "
)

# keyword -> (name, kcal, protein, carbs, fat)
_FOODS = {
    "chicken rice": ("Hainanese chicken rice", 600, 28, 80, 20),
    "laksa": ("Laksa", 590, 22, 60, 29),
    "nasi lemak": ("Nasi lemak", 640, 20, 80, 27),
    "kway teow": ("Char kway teow", 740, 20, 90, 32),
    "prata": ("Roti prata", 300, 6, 40, 13),
    "kaya toast": ("Kaya toast set with soft-boiled eggs", 420, 16, 52, 16),
    "fish soup": ("Sliced fish soup with rice", 450, 32, 58, 8),
    "yong tau foo": ("Yong tau foo soup", 420, 24, 50, 12),
    "salad": ("Salad", 250, 10, 18, 15),
    "burger": ("Burger", 650, 30, 50, 33),
    "pizza": ("Pizza slices", 600, 24, 70, 24),
    "egg": ("Eggs", 180, 14, 2, 12),
    "oat": ("Oatmeal", 300, 10, 50, 6),
}


def gemini_api_key() -> str:
    """Return the configured Gemini key with surrounding whitespace/quotes stripped."""
    return (settings.GEMINI_API_KEY or "").strip().strip('"').strip("'").strip()


def _is_placeholder(key: str) -> bool:
    k = (key or "").strip().lower()
    return not k or k.startswith("your") or "placeholder" in k or "paste" in k or k in {"changeme", "xxx"}


def _extract_text(data: dict) -> str:
    return data["candidates"][0]["content"]["parts"][0]["text"]


async def _discover_available_models(client: httpx.AsyncClient, key: str) -> list[str]:
    """Query /v1beta/models to find exact Flash/Lite model names enabled on this API key."""
    global _discovered_models
    if _discovered_models:
        return _discovered_models
    try:
        r = await client.get(MODELS_LIST_URL, headers={"x-goog-api-key": key})
        if r.status_code != 200:
            return []
        raw_models = r.json().get("models", [])
        usable = []
        for m in raw_models:
            methods = m.get("supportedGenerationMethods", [])
            name = m.get("name", "").removeprefix("models/")
            low = name.lower()
            if "generateContent" not in methods:
                continue
            if any(skip in low for skip in ("tts", "embedding", "transcribe", "robotics", "lyria", "imagen", "veo", "computer-use")):
                continue
            if "gemini" in low or "gemma" in low:
                usable.append(name)

        def _priority(n: str) -> tuple[int, str]:
            ln = n.lower()
            if "flash-lite" in ln and ("3.1" in ln or "3.5" in ln):
                return (0, n)
            if "flash-lite" in ln and "2.5" in ln:
                return (1, n)
            if "flash-lite" in ln:
                return (2, n)
            if "flash" in ln and "image" not in ln:
                return (3, n)
            if "gemini" in ln:
                return (4, n)
            return (5, n)

        usable.sort(key=_priority)
        if usable:
            _discovered_models = usable
            logger.info("Discovered usable Gemini models: %s", usable[:6])
        return usable
    except Exception as exc:
        logger.warning("Model discovery failed: %s", type(exc).__name__)
        return []


async def gemini_generate(parts: list[dict], json_mode: bool = False, parser=None,
                          timeout: float = 30):
    """Try candidate Gemini models in order, plus auto-discovered models if static names fail."""
    key = gemini_api_key()
    parse = parser or _extract_text
    last_exc: Exception = RuntimeError("no Gemini models configured")
    async with httpx.AsyncClient(timeout=timeout) as client:
        candidates = list(GEMINI_MODELS)
        tried: set[str] = set()
        for pass_idx in range(2):
            for model in candidates:
                if model in tried:
                    continue
                tried.add(model)
                body: dict = {"contents": [{"parts": parts}]}
                if json_mode and "gemma" not in model.lower():
                    body["generationConfig"] = {"responseMimeType": "application/json"}
                try:
                    resp = await client.post(
                        GEMINI_URL_TEMPLATE.format(model=model),
                        json=body,
                        headers={"x-goog-api-key": key},
                    )
                    resp.raise_for_status()
                    return parse(resp.json())
                except Exception as exc:
                    logger.warning(
                        "Gemini model %s failed (%s); trying next",
                        model,
                        type(exc).__name__,
                    )
                    last_exc = exc
            if pass_idx == 0:
                discovered = await _discover_available_models(client, key)
                candidates = [m for m in discovered if m not in tried]
                if not candidates:
                    break
    raise last_exc


def _meal_type_for(hour: int) -> str:
    if 5 <= hour < 11:
        return "breakfast"
    if 11 <= hour < 16:
        return "lunch"
    if 16 <= hour < 22:
        return "dinner"
    return "snack"


def _fallback_analysis(caption: str | None, user_timezone: str) -> VisionMealAnalysis:
    from zoneinfo import ZoneInfo
    try:
        hour = datetime.now(ZoneInfo(user_timezone)).hour
    except Exception:
        hour = datetime.now(timezone.utc).hour
    text = (caption or "").lower()
    for key, (name, kcal, p, c, f) in _FOODS.items():
        if key in text:
            return VisionMealAnalysis(
                description=name, meal_type=_meal_type_for(hour), calories=kcal, protein_g=p,
                carbs_g=c, fat_g=f, confidence_score=0.4,
                ai_feedback="Estimated from caption (offline mode); verify portion size.")
    m = re.search(r"(\d{2,4})\s*(?:kcal|cal)", text)
    kcal = int(m.group(1)) if m else 500
    return VisionMealAnalysis(
        description=(caption or "Unidentified meal").strip() or "Unidentified meal",
        meal_type=_meal_type_for(hour), calories=kcal, protein_g=round(kcal * 0.2 / 4, 1),
        carbs_g=round(kcal * 0.5 / 4, 1), fat_g=round(kcal * 0.3 / 9, 1),
        confidence_score=0.3,
        ai_feedback="Generic estimate (offline mode); add a caption for better accuracy.")


def _parse_response(data: dict) -> VisionMealAnalysis:
    text = _extract_text(data)
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    m = re.search(r"\{.*\}", text, flags=re.S)
    if m:
        text = m.group(0)
    raw = json.loads(text)
    mt = str(raw.get("meal_type", "snack")).lower()
    if mt not in {"breakfast", "lunch", "dinner", "snack"}:
        mt = "snack"
    conf = min(1.0, max(0.0, float(raw.get("confidence_score", 0.5))))
    return VisionMealAnalysis(
        description=str(raw.get("description", "Meal")), meal_type=mt,
        calories=max(0, int(float(raw.get("calories", 0)))),
        protein_g=max(0.0, float(raw.get("protein_g", 0))),
        carbs_g=max(0.0, float(raw.get("carbs_g", 0))),
        fat_g=max(0.0, float(raw.get("fat_g", 0))),
        confidence_score=conf, ai_feedback=str(raw.get("ai_feedback", "")))


async def analyze_meal_photo(image_bytes: bytes, caption: str | None = None,
                             user_timezone: str = "Asia/Singapore") -> VisionMealAnalysis:
    if _is_placeholder(gemini_api_key()):
        return _fallback_analysis(caption, user_timezone)
    prompt = PROMPT + (f" User caption: {caption}" if caption else "")
    parts = [
        {"text": prompt},
        {"inline_data": {"mime_type": "image/jpeg",
                         "data": base64.b64encode(image_bytes).decode()}},
    ]
    try:
        return await gemini_generate(parts, json_mode=True, parser=_parse_response)
    except Exception as exc:  # offline / API / parse failure on all models
        logger.warning("Gemini vision failed (%s); using fallback", type(exc).__name__)
        return _fallback_analysis(caption, user_timezone)


async def analyze_meal_text(description: str,
                            user_timezone: str = "Asia/Singapore") -> VisionMealAnalysis:
    if _is_placeholder(gemini_api_key()):
        return _fallback_analysis(description, user_timezone)
    try:
        return await gemini_generate([{"text": TEXT_PROMPT + description}], json_mode=True,
                                     parser=_parse_response)
    except Exception as exc:
        logger.warning("Gemini text analysis failed (%s); using fallback", type(exc).__name__)
        return _fallback_analysis(description, user_timezone)


async def log_meal_from_analysis(session: AsyncSession, user: User, analysis: VisionMealAnalysis,
                                 logged_at_utc: datetime | None = None) -> MealLog:
    ts = logged_at_utc or datetime.now(timezone.utc)
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    meal = MealLog(
        user_id=user.id, logged_at_utc=ts,
        local_date=resolve_user_local_date(ts, user.timezone),
        meal_type=analysis.meal_type, description=analysis.description,
        calories=analysis.calories, protein_g=analysis.protein_g, carbs_g=analysis.carbs_g,
        fat_g=analysis.fat_g, confidence_score=analysis.confidence_score,
        ai_feedback=analysis.ai_feedback)
    session.add(meal)
    await session.commit()
    await session.refresh(meal)
    return meal
