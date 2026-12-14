"""Optional, single-attempt advice from an OpenAI-compatible local model."""

import json
from urllib.request import Request, urlopen

from core.state import supervisor_context


class Supervisor:
    def __init__(self, settings):
        self.url = settings["local_supervisor_url"].strip()
        self.model = settings["local_supervisor_model"]

    def _complete(self, instruction, data, tokens):
        if not self.url:
            return ""
        try:
            payload = {
                "model": self.model, "temperature": 0, "max_tokens": tokens,
                "messages": [
                    {"role": "system", "content": instruction},
                    {"role": "user", "content": json.dumps(data, ensure_ascii=False)},
                ],
            }
            request = Request(self.url, data=json.dumps(payload).encode("utf-8"),
                              headers={"Content-Type": "application/json"})
            with urlopen(request, timeout=8.0) as response:
                text = json.loads(response.read(1_048_576))["choices"][0]["message"]["content"]
            if isinstance(text, str):
                text.encode("utf-8")
                return text.strip()
        except Exception:
            # This service is optional, including when its HTTP/JSON implementation is broken.
            return ""
        return ""

    def answer(self, project_dir, pending):
        if not self.url:
            return ""
        try:
            context = supervisor_context(project_dir)
        except (OSError, ValueError):
            return ""
        text = self._complete(
            "Answer the clarification briefly in the user's language using the task and project state. "
            "Return plain text only. Never authorize commands. If a personal decision is required return NEED_USER.",
            {"task": pending.request, "question": pending.question, "state": context}, 256)
        if text == "NEED_USER" or "@@@" in text or "<<<" in text or len(text) > 1500:
            return ""
        return text

    def repair(self, response, error):
        return self._complete(
            "Return only the complete GRAFT response. Fix protocol delimiters only. Preserve every action, "
            "path, payload and command exactly. PATCH uses @@@SEARCH@@@ then @@@REPLACE@@@ then @@@END@@@. "
            "If WRITE/PATCH lacks a final update, add @@@UPDATE_GRAFT@@@ with ## [TRACE] and a short note "
            "then @@@END@@@ before optional SAY, ASK or DONE. Each tag occupies its own line.",
            {"parse_error": str(error), "response": response}, 8192)

    def classify(self, provider, buttons):
        label = self._complete(
            "Classify the provider UI. Reply with one label only: rate_limited, regenerate_needed, unknown_ui.",
            {"provider": provider, "buttons": [s[:80] for s in buttons[:30] if isinstance(s, str)]}, 16)
        return label if label in {"rate_limited", "regenerate_needed", "unknown_ui"} else ""
