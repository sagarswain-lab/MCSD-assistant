"""Question selection and filters for practice mode."""
from __future__ import annotations

import random
from typing import Any, Iterable

from database.db import Database


class QuestionEngine:
    def __init__(self, db: Database):
        self.db = db

    def topics(self, lab: int | None = None) -> list[str]:
        questions = self.db.questions(lab_number=lab)
        topics: set[str] = set()
        for question in questions:
            for topic in (question.get("topics") or "").split():
                if len(topic) > 3:
                    topics.add(topic)
        return sorted(topics)[:80]

    def select(self, lab: int | None = None, topic: str | None = None,
               difficulty: str | None = None,
               exclude: Iterable[int] = ()) -> list[dict[str, Any]]:
        excluded = set(exclude)
        questions = [
            q for q in self.db.questions(lab_number=lab)
            if q["id"] not in excluded
        ]
        if difficulty and difficulty != "all":
            questions = [q for q in questions if q.get("difficulty") == difficulty]
        if topic:
            needle = topic.lower()
            questions = [
                q for q in questions
                if needle in (q.get("topics") or "").lower()
                or needle in q.get("prompt", "").lower()
            ]
        return questions

    def random_question(self, lab: int | None = None, topic: str | None = None,
                        difficulty: str | None = None,
                        exclude: Iterable[int] = ()) -> dict[str, Any] | None:
        questions = self.select(lab, topic, difficulty, exclude)
        if not questions:
            return None
        return random.choice(questions)

    def generate_practice_question(self, llm: Any, lab: int | None,
                                   topic: str) -> dict[str, Any] | None:
        """Use the local model to generate an extra exercise, clearly marked."""
        if not llm or not getattr(llm, "available", False):
            return None
        prompt = (
            f"Create one beginner-friendly practice question for MCSD Lab {lab or 'general'} "
            f"on the topic '{topic}'. Return only the question and a short hint. "
            "Do not claim it is an official lab question."
        )
        try:
            text = llm.generate(prompt, mode="practice", max_tokens=220)
        except Exception:
            return None
        return {
            "id": -1,
            "lab_number": lab,
            "section": "Generated Practice",
            "question_number": "AI",
            "prompt": text,
            "answer": "",
            "language": "python" if "python" in text.lower() else "theory",
            "difficulty": "generated",
            "topics": topic,
            "is_official": 0,
        }
