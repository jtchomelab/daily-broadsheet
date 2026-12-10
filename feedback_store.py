import json
from pathlib import Path

from feed_sources import tokenize

FEEDBACK_PATH = Path(__file__).with_name("feedback.json")


def load_feedback() -> dict:
    if not FEEDBACK_PATH.exists():
        return {"weights": {}, "votes": {}}
    return json.loads(FEEDBACK_PATH.read_text(encoding="utf-8"))


def feedback_rating(target_date: str, story_id: str) -> str | None:
    key = f"{target_date}:{story_id}"
    return load_feedback().get("votes", {}).get(key, {}).get("rating")


def record_feedback(
    target_date: str,
    story_id: str,
    category: str,
    rating: str,
    headline: str,
    deck: str,
) -> None:
    if rating not in {"up", "down"}:
        raise ValueError("Feedback rating must be 'up' or 'down'.")

    feedback = load_feedback()
    weights = feedback.setdefault("weights", {}).setdefault(category, {})
    votes = feedback.setdefault("votes", {})
    key = f"{target_date}:{story_id}"
    previous = votes.get(key)
    tokens = sorted(tokenize(f"{headline} {deck}"))
    new_value = 1 if rating == "up" else -1

    if previous:
        previous_value = 1 if previous["rating"] == "up" else -1
        previous_weights = feedback.setdefault("weights", {}).setdefault(
            previous["category"], {}
        )
        for token in previous["tokens"]:
            previous_weights[token] = previous_weights.get(token, 0) - previous_value
            if previous_weights[token] == 0:
                del previous_weights[token]

    for token in tokens:
        weights[token] = weights.get(token, 0) + new_value
    votes[key] = {"category": category, "rating": rating, "tokens": tokens}

    temporary_path = FEEDBACK_PATH.with_suffix(".tmp")
    temporary_path.write_text(
        json.dumps(feedback, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    temporary_path.replace(FEEDBACK_PATH)


def rank_clusters_by_feedback(clusters: list[list[dict]], category: str) -> None:
    weights = load_feedback().get("weights", {}).get(category, {})

    def preference_score(cluster: list[dict]) -> int:
        candidate_tokens = set()
        for item in cluster:
            candidate_tokens.update(tokenize(f"{item['title']} {item.get('summary', '')}"))
        return sum(weights.get(token, 0) for token in candidate_tokens)

    clusters.sort(
        key=lambda cluster: (
            preference_score(cluster),
            len(cluster),
            1 if any(item.get("image") for item in cluster) else 0,
        ),
        reverse=True,
    )


def rank_items_by_feedback(items: list[dict], category: str) -> None:
    weights = load_feedback().get("weights", {}).get(category, {})
    items.sort(
        key=lambda item: sum(
            weights.get(token, 0)
            for token in tokenize(f"{item['title']} {item.get('summary', '')}")
        ),
        reverse=True,
    )
