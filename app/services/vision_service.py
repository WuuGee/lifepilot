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
    "gemini-3.1-flash-lite-preview",
    "gemini-3.5-flash-lite-preview",
    "gemini-2.5-flash-lite",
    "gemini-3-flash-preview",
    "gemma-3-27b-it",
    "gemma-4-31b-it",
    "gemma-4-26b-it",
    "gemini-1.5-flash",
]

# Stop cascading once the network itself looks down (connection errors on consecutive models).
MAX_CONSECUTIVE_TRANSPORT_ERRORS = 3

_last_gemini_error: str = ""
_last_working_model: str | None = None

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


def detect_image_mime(image_bytes: bytes) -> str:
    """Detect the image MIME type from magic bytes (PNG / WebP / default JPEG)."""
    b = image_bytes or b""
    if b.startswith(b"\x89PNG"):
        return "image/png"
    if len(b) >= 12 and b[:4] == b"RIFF" and b[8:12] == b"WEBP":
        return "image/webp"
    return "image/jpeg"


def _resp_status(resp) -> int | None:
    status = getattr(resp, "status_code", getattr(resp, "status", None))
    return status if isinstance(status, int) else None


def _short_resp_message(resp) -> str:
    """Best-effort short error message from a Gemini error response (never raises)."""
    try:
        data = resp.json()
        msg = (data.get("error") or {}).get("message", "") if isinstance(data, dict) else ""
    except Exception:
        msg = ""
    if not msg:
        try:
            msg = str(getattr(resp, "text", "") or "")
        except Exception:
            msg = ""
    msg = " ".join(msg.split())
    return msg[:80]


def _describe_error(exc: Exception, resp=None) -> str:
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code if exc.response is not None else None
        if resp is not None and _resp_status(resp) is not None:
            status = _resp_status(resp)
        msg = _short_resp_message(resp) if resp is not None else ""
        return f"HTTP {status}" + (f" ({msg})" if msg else "")
    return type(exc).__name__


async def _post_model(client, model: str, body: dict, key: str):
    return await client.post(
        GEMINI_URL_TEMPLATE.format(model=model),
        json=body,
        headers={"x-goog-api-key": key},
    )


async def gemini_generate(parts: list[dict], json_mode: bool = False, parser=None,
                          timeout: float = 30):
    """Try candidate Gemini models in order, plus auto-discovered models if static names fail.

    When json_mode is on and a model replies HTTP 400 (e.g. Gemma / some Flash-Lite previews
    reject responseMimeType), the same model is retried once without generationConfig.
    """
    global _last_gemini_error, _last_working_model
    key = gemini_api_key()
    parse = parser or _extract_text
    last_exc: Exception = RuntimeError("no Gemini models configured")
    errors: list[str] = []
    transport_errors = 0
    aborted = False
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
                resp = None
                try:
                    resp = await _post_model(client, model, body, key)
                    transport_errors = 0
                    if _resp_status(resp) == 400 and "generationConfig" in body:
                        logger.info("Model %s rejected generationConfig (400); retrying plain",
                                    model)
                        plain = {"contents": body["contents"]}
                        resp = await _post_model(client, model, plain, key)
                    resp.raise_for_status()
                    result = parse(resp.json())
                    _last_working_model = model
                    _last_gemini_error = "; ".join(errors)
                    return result
                except Exception as exc:
                    if isinstance(exc, httpx.TransportError):
                        transport_errors += 1
                    desc = _describe_error(exc, resp)
                    errors.append(f"{model}: {desc}")
                    logger.warning("Gemini model %s failed (%s); trying next", model, desc)
                    last_exc = exc
                    if transport_errors >= MAX_CONSECUTIVE_TRANSPORT_ERRORS:
                        aborted = True
                        break
            if aborted:
                break
            if pass_idx == 0:
                discovered = await _discover_available_models(client, key)
                candidates = [m for m in discovered if m not in tried]
                if not candidates:
                    break
    _last_gemini_error = "; ".join(errors) or type(last_exc).__name__
    raise last_exc


def _mask_key(key: str) -> str:
    if len(key) <= 8:
        return f"{key[:2]}...(len={len(key)})"
    return f"{key[:4]}...{key[-4:]}, len={len(key)}"


async def diagnose_gemini_connection() -> str:
    """Human-readable multi-line diagnostic report on the Gemini/Gemma connection."""
    key = gemini_api_key()
    lines = ["🔎 AI diagnostics"]
    if _is_placeholder(key):
        lines.append("Key status: MISSING / PLACEHOLDER")
        lines.append("Set GEMINI_API_KEY in your environment (Render dashboard) and redeploy.")
        return "\n".join(lines)
    lines.append(f"Key status: Configured ({_mask_key(key)})")

    try:
        async with httpx.AsyncClient(timeout=15) as client:
            r = await client.get(MODELS_LIST_URL, headers={"x-goog-api-key": key})
            status = _resp_status(r)
            if status != 200:
                lines.append(f"Model list: HTTP {status} ({_short_resp_message(r)})")
            else:
                names = [
                    m.get("name", "").removeprefix("models/")
                    for m in r.json().get("models", [])
                    if "generateContent" in m.get("supportedGenerationMethods", [])
                ]
                lines.append(f"Model list: {len(names)} generateContent models")
                for n in names[:8]:
                    lines.append(f"  • {n}")
    except Exception as exc:
        lines.append(f"Model list: failed ({type(exc).__name__})")

    try:
        await gemini_generate([{"text": "Reply with OK"}], timeout=15)
        lines.append(f"Working model: {_last_working_model}")
        if _last_gemini_error:
            lines.append(f"Earlier failures: {_last_gemini_error[:300]}")
    except Exception:
        lines.append(f"All models failed: {_last_gemini_error[:500]}")
    return "\n".join(lines)


def _meal_type_for(hour: int) -> str:
    if 5 <= hour < 11:
        return "breakfast"
    if 11 <= hour < 16:
        return "lunch"
    if 16 <= hour < 22:
        return "dinner"
    return "snack"


def _fallback_analysis(caption: str | None, user_timezone: str,
                       error_hint: str | None = None) -> VisionMealAnalysis:
    from zoneinfo import ZoneInfo
    diag = f" [Diag: {error_hint[:120]}]" if error_hint else ""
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
                ai_feedback="Estimated from caption (offline mode); verify portion size." + diag)
    m = re.search(r"(\d{2,4})\s*(?:kcal|cal)", text)
    kcal = int(m.group(1)) if m else 500
    return VisionMealAnalysis(
        description=(caption or "Unidentified meal").strip() or "Unidentified meal",
        meal_type=_meal_type_for(hour), calories=kcal, protein_g=round(kcal * 0.2 / 4, 1),
        carbs_g=round(kcal * 0.5 / 4, 1), fat_g=round(kcal * 0.3 / 9, 1),
        confidence_score=0.3,
        ai_feedback="Generic estimate (offline mode); add a caption for better accuracy." + diag)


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
        {"inline_data": {"mime_type": detect_image_mime(image_bytes),
                         "data": base64.b64encode(image_bytes).decode()}},
    ]
    try:
        return await gemini_generate(parts, json_mode=True, parser=_parse_response)
    except Exception as exc:  # offline / API / parse failure on all models
        vision_error = _last_gemini_error or type(exc).__name__
        logger.warning("Gemini vision failed (%s); trying caption/fallback", vision_error)
    if caption and caption.strip():
        # Text-only models may still work even if every model rejected inline image data.
        return await analyze_meal_text(caption, user_timezone, _vision_error=vision_error)
    return _fallback_analysis(caption, user_timezone, error_hint=vision_error)


async def analyze_meal_text(description: str, user_timezone: str = "Asia/Singapore",
                            _vision_error: str | None = None) -> VisionMealAnalysis:
    if _is_placeholder(gemini_api_key()):
        return _fallback_analysis(description, user_timezone)
    try:
        return await gemini_generate([{"text": TEXT_PROMPT + description}], json_mode=True,
                                     parser=_parse_response)
    except Exception as exc:
        hint = _last_gemini_error or type(exc).__name__
        if _vision_error and _vision_error != hint:
            hint = f"vision: {_vision_error} | text: {hint}"
        logger.warning("Gemini text analysis failed (%s); using fallback", hint)
        return _fallback_analysis(description, user_timezone, error_hint=hint)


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
