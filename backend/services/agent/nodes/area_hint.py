"""The hotel card's AI area tag: one place this trip might want to stay near."""
import json
from typing import Optional

from services.agent.llm import LLMError, generate
from services.agent.prompts import AREA_SUGGESTION_PROMPT
from services.agent.state import TripConstraints

AREA_NAME_MAX_CHARS = 40


def suggest_area(model: Optional[str], c: TripConstraints) -> Optional[str]:
    """A short place name ("Disney World") for the destination, or None. One low-effort AI
    call; any failure or odd reply is None, since it's only a suggestion."""
    place = c.destination_place
    if not model or place is None:
        return None
    context = {"destination": f"{place.city}, {place.state}", "activities": c.activities or [],
               "hotel_wishes": c.hotel_preferences}
    try:
        raw = generate(model, AREA_SUGGESTION_PROMPT, json.dumps(context))
        start, end = raw.find("{"), raw.rfind("}")
        name = json.loads(raw[start:end + 1]).get("name") if start >= 0 else None
    except (LLMError, ValueError, AttributeError):
        return None
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > AREA_NAME_MAX_CHARS:
        return None
    return name.strip()
