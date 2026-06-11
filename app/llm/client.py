from __future__ import annotations

import json
import re
import time
from typing import Any

import requests

from app.config import AppConfig


class LLMClient:
    MAX_JSON_RETRY_TOKENS = 36000
    MAX_REQUEST_ATTEMPTS = 3
    REQUEST_RETRY_SLEEP_SECONDS = 2.0

    def __init__(self, config: AppConfig):
        self._config = config

    def chat(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        temperature: float = 0.1,
        max_tokens: int = 2000,
    ) -> str:
        payload = json.dumps(
            {
                "model": self._config.siliconflow_model,
                "temperature": temperature,
                "max_tokens": max_tokens,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            }
        )
        endpoint = self._config.siliconflow_base_url.rstrip("/") + "/chat/completions"
        last_request_error: requests.RequestException | None = None
        for attempt in range(1, self.MAX_REQUEST_ATTEMPTS + 1):
            try:
                response = requests.post(
                    endpoint,
                    data=payload,
                    headers={
                        "Authorization": f"Bearer {self._config.siliconflow_api_key}",
                        "Content-Type": "application/json",
                    },
                    timeout=self._config.llm_timeout,
                )
                response.raise_for_status()
                body = response.text
                break
            except requests.HTTPError as exc:
                detail = exc.response.text if exc.response is not None else str(exc)
                status_code = exc.response.status_code if exc.response is not None else None
                should_retry = status_code is not None and status_code >= 500 and attempt < self.MAX_REQUEST_ATTEMPTS
                if should_retry:
                    time.sleep(self.REQUEST_RETRY_SLEEP_SECONDS * attempt)
                    continue
                raise RuntimeError(f"SiliconFlow request failed: {detail}") from exc
            except requests.RequestException as exc:
                last_request_error = exc
                if attempt < self.MAX_REQUEST_ATTEMPTS:
                    time.sleep(self.REQUEST_RETRY_SLEEP_SECONDS * attempt)
                    continue
                raise RuntimeError(f"SiliconFlow connection failed: {exc}") from exc
        else:
            raise RuntimeError(f"SiliconFlow connection failed: {last_request_error}")

        parsed = json.loads(body)
        choices = parsed.get("choices", [])
        if not choices:
            raise RuntimeError("SiliconFlow response did not include choices.")
        return self._extract_message_text(choices[0].get("message", {}))

    def chat_json(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        temperature: float = 0.1,
        max_tokens: int = 2000,
    ) -> dict[str, Any]:
        last_error: json.JSONDecodeError | None = None
        token_attempts = self._json_token_attempts(max_tokens)
        final_attempt_tokens = token_attempts[-1]
        for attempt_max_tokens in token_attempts:
            raw = self.chat(
                system_prompt,
                user_prompt,
                temperature=temperature,
                max_tokens=attempt_max_tokens,
            )
            first_error: json.JSONDecodeError | None = None
            try:
                return self._parse_json_content(raw)
            except json.JSONDecodeError as exc:
                first_error = exc
                last_error = exc
                if self._looks_truncated_json(raw):
                    if attempt_max_tokens != final_attempt_tokens:
                        continue

            repair_prompt = (
                "The previous model response was intended to be JSON but was invalid. "
                "Return only valid JSON with the same fields and values. Do not add commentary.\n\n"
                f"Invalid response:\n{raw}"
            )
            repaired = self.chat(
                "You repair invalid JSON. Return valid JSON only.",
                repair_prompt,
                temperature=0.0,
                max_tokens=attempt_max_tokens,
            )
            try:
                return self._parse_json_content(repaired)
            except json.JSONDecodeError as second_error:
                last_error = json.JSONDecodeError(
                    self._build_json_error_message(
                        first_error or second_error,
                        second_error,
                        raw,
                        repaired,
                        attempt_max_tokens,
                    ),
                    second_error.doc,
                    second_error.pos,
                )
                if (
                    self._looks_truncated_json(raw)
                    or self._looks_truncated_json(repaired)
                ) and attempt_max_tokens != final_attempt_tokens:
                    continue
                raise last_error from second_error
        if last_error is not None:
            raise last_error
        raise json.JSONDecodeError("Could not parse JSON response.", "", 0)

    @classmethod
    def _parse_json_content(cls, raw: str) -> dict[str, Any]:
        cleaned = cls._extract_json_candidate(raw)
        candidates = [cleaned]
        repaired = cls._repair_json_candidate(cleaned)
        if repaired != cleaned:
            candidates.append(repaired)
        last_error: json.JSONDecodeError | None = None
        for candidate in candidates:
            for strict in (True, False):
                try:
                    parsed = json.loads(candidate) if strict else json.loads(candidate, strict=False)
                except json.JSONDecodeError as exc:
                    last_error = exc
                    continue
                if not isinstance(parsed, dict):
                    last_error = json.JSONDecodeError("Expected a JSON object.", candidate, 0)
                    continue
                return parsed
            if last_error is not None:
                for salvaged in cls._salvage_json_candidates(candidate, last_error):
                    for strict in (True, False):
                        try:
                            parsed = json.loads(salvaged) if strict else json.loads(salvaged, strict=False)
                        except json.JSONDecodeError as exc:
                            last_error = exc
                            continue
                        if not isinstance(parsed, dict):
                            last_error = json.JSONDecodeError("Expected a JSON object.", salvaged, 0)
                            continue
                        return parsed
        if last_error is not None:
            raise last_error
        raise json.JSONDecodeError("Could not parse JSON response.", cleaned, 0)

    @classmethod
    def _extract_json_candidate(cls, raw: str) -> str:
        cleaned = cls._strip_json_fence(raw)
        fence_match = re.search(r"```(?:json)?\s*(.*?)```", cleaned, flags=re.DOTALL | re.IGNORECASE)
        if fence_match:
            cleaned = fence_match.group(1).strip()
        if cleaned.startswith("{") and cleaned.endswith("}"):
            return cleaned
        object_candidates = cls._find_json_object_candidates(cleaned)
        if object_candidates:
            return object_candidates[-1]
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end != -1 and end > start:
            return cleaned[start : end + 1]
        return cleaned

    @classmethod
    def _extract_message_text(cls, message: dict[str, Any]) -> str:
        content = message.get("content")
        text = cls._content_to_text(content)
        if text.strip():
            return text

        # Some SiliconFlow models expose the usable answer only via
        # `reasoning_content`, while leaving `content` empty.
        reasoning = cls._content_to_text(
            message.get("reasoning_content") or message.get("reasoning")
        )
        if reasoning.strip():
            recovered = cls._recover_answer_from_reasoning(reasoning)
            if recovered.strip():
                return recovered
        return text

    @staticmethod
    def _content_to_text(content: Any) -> str:
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            chunks: list[str] = []
            for part in content:
                if isinstance(part, str):
                    chunks.append(part)
                elif isinstance(part, dict):
                    text = part.get("text")
                    if isinstance(text, str):
                        chunks.append(text)
            return "".join(chunks)
        return ""

    @classmethod
    def _recover_answer_from_reasoning(cls, reasoning: str) -> str:
        for pattern in (
            r"```json\s*(\{.*?\})\s*```",
            r"Raw JSON:\s*`(\{.*?\})`",
            r"Final:\s*`(\{.*?\})`",
            r"Output:\s*`(\{.*?\})`",
        ):
            matches = re.findall(pattern, reasoning, flags=re.DOTALL | re.IGNORECASE)
            if matches:
                return matches[-1].strip()

        object_candidates = cls._find_json_object_candidates(reasoning)
        if object_candidates:
            return object_candidates[-1]
        return reasoning

    @staticmethod
    def _find_json_object_candidates(text: str) -> list[str]:
        candidates: list[str] = []
        stack: list[str] = []
        start_index: int | None = None
        in_string = False
        escape = False

        for index, ch in enumerate(text):
            if in_string:
                if escape:
                    escape = False
                    continue
                if ch == "\\":
                    escape = True
                    continue
                if ch == '"':
                    in_string = False
                continue

            if ch == '"':
                in_string = True
                continue
            if ch == "{":
                if not stack:
                    start_index = index
                stack.append("}")
                continue
            if ch == "[":
                stack.append("]")
                continue
            if ch in {"}", "]"}:
                if not stack:
                    continue
                expected = stack[-1]
                if ch != expected:
                    continue
                stack.pop()
                if ch == "}" and not stack and start_index is not None:
                    candidates.append(text[start_index : index + 1].strip())
                    start_index = None
        return candidates

    @classmethod
    def _json_token_attempts(cls, max_tokens: int) -> list[int]:
        attempts = [max_tokens]
        multipliers: tuple[int, ...]
        if max_tokens >= 2000:
            multipliers = (2, 3, 4, 5)
        elif max_tokens >= 1200:
            multipliers = (2, 3, 4)
        elif max_tokens >= 600:
            multipliers = (2, 3)
        else:
            multipliers = ()
        for multiplier in multipliers:
            capped = min(max_tokens * multiplier, cls.MAX_JSON_RETRY_TOKENS)
            if capped > attempts[-1]:
                attempts.append(capped)
        return attempts

    @staticmethod
    def _looks_truncated_json(raw: str) -> bool:
        stripped = LLMClient._strip_json_fence(raw).rstrip()
        if not stripped:
            return False
        return not stripped.endswith("}")

    @staticmethod
    def _strip_json_fence(raw: str) -> str:
        cleaned = raw.strip()
        if cleaned.startswith("```"):
            cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, count=1, flags=re.IGNORECASE)
            if cleaned.endswith("```"):
                cleaned = cleaned[:-3].rstrip()
        return cleaned

    @classmethod
    def _repair_json_candidate(cls, raw: str) -> str:
        stack: list[str] = []
        repaired: list[str] = []
        in_string = False
        escape = False

        for ch in raw:
            if in_string:
                if escape:
                    if ch in {'"', "\\", "/", "b", "f", "n", "r", "t", "u"}:
                        repaired.append(ch)
                    elif ch == "\n":
                        repaired.append("n")
                    elif ch == "\r":
                        repaired.append("r")
                    elif ch == "\t":
                        repaired.append("t")
                    else:
                        repaired.append("\\")
                        if ord(ch) < 0x20:
                            repaired.append(f"u{ord(ch):04x}")
                        else:
                            repaired.append(ch)
                    escape = False
                    continue
                if ch == "\\":
                    repaired.append("\\")
                    escape = True
                    continue
                if ch == '"':
                    repaired.append('"')
                    in_string = False
                    continue
                if ch == "\n":
                    repaired.append("\\n")
                    continue
                if ch == "\r":
                    repaired.append("\\r")
                    continue
                if ch == "\t":
                    repaired.append("\\t")
                    continue
                if ord(ch) < 0x20:
                    repaired.append(f"\\u{ord(ch):04x}")
                    continue
                repaired.append(ch)
                continue

            if ch == '"':
                repaired.append('"')
                in_string = True
                continue
            if ch == "{":
                stack.append("}")
                repaired.append(ch)
                continue
            if ch == "[":
                stack.append("]")
                repaired.append(ch)
                continue
            if ch in {"}", "]"}:
                if stack and ch == stack[-1]:
                    stack.pop()
                    repaired.append(ch)
                continue
            repaired.append(ch)

        if escape:
            repaired.append("\\")
        if in_string:
            repaired.append('"')
        while stack:
            repaired.append(stack.pop())

        repaired_text = "".join(repaired)
        while True:
            next_text = re.sub(r",\s*([}\]])", r"\1", repaired_text)
            if next_text == repaired_text:
                break
            repaired_text = next_text
        return repaired_text

    @classmethod
    def _salvage_json_candidates(cls, candidate: str, error: json.JSONDecodeError) -> list[str]:
        salvage_points = [error.pos]
        for marker in (",", "{", "["):
            idx = candidate.rfind(marker, 0, error.pos)
            if idx != -1:
                salvage_points.append(idx)

        salvaged: list[str] = []
        seen: set[str] = set()
        for point in salvage_points:
            prefix = candidate[:point].rstrip()
            while prefix and prefix[-1] in {",", ":", "{", "["}:
                prefix = prefix[:-1].rstrip()
            if not prefix.startswith("{"):
                continue
            repaired = cls._repair_json_candidate(prefix)
            if repaired and repaired not in seen:
                seen.add(repaired)
                salvaged.append(repaired)
        return salvaged

    def _build_json_error_message(
        self,
        first_error: json.JSONDecodeError,
        second_error: json.JSONDecodeError,
        raw: str,
        repaired: str,
        attempt_max_tokens: int,
    ) -> str:
        possible_truncation = self._looks_truncated_json(raw) or self._looks_truncated_json(repaired)
        truncation_note = (
            f" Possible response truncation at max_tokens={attempt_max_tokens}."
            if possible_truncation
            else ""
        )
        return (
            "Could not parse JSON after repair."
            f"{truncation_note} First error: {first_error}; repair error: {second_error}"
        )

    def smoke_test(self) -> str:
        return self.chat(
            "You are a helpful assistant. Reply with a short acknowledgement.",
            "Reply with OK only.",
            max_tokens=5,
        )
