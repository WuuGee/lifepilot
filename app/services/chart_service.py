import io
from datetime import date

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402


def _render(fig) -> bytes:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=100)
    plt.close(fig)
    return buf.getvalue()


def generate_weight_trend_chart(dates: list[date], weights: list[float],
                                goal_weight_kg: float = 55.0) -> bytes:
    fig, ax = plt.subplots(figsize=(8, 4))
    if dates:
        ax.plot(dates, weights, marker="o", color="tab:blue", label="Weight")
    ax.axhline(goal_weight_kg, color="green", linestyle="--", label=f"Goal {goal_weight_kg:g} kg")
    ax.set_title("Weight Trend")
    ax.set_ylabel("kg")
    ax.legend()
    ax.grid(alpha=0.3)
    fig.autofmt_xdate()
    return _render(fig)


def generate_calorie_trend_chart(dates: list[date], calories_in: list[int],
                                 target_kcal: int) -> bytes:
    fig, ax = plt.subplots(figsize=(8, 4))
    if dates:
        ax.bar(dates, calories_in, color="tab:orange", label="Calories in")
    ax.axhline(target_kcal, color="red", linestyle="--", label=f"Target {target_kcal} kcal")
    ax.set_title("Calorie Trend")
    ax.set_ylabel("kcal")
    ax.legend()
    ax.grid(alpha=0.3)
    fig.autofmt_xdate()
    return _render(fig)
