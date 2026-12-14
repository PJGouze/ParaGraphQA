"""Answer-blind generation adapters. Ollama requests are restricted to loopback."""
import json
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .controlled_language import render
from .semantic import ParseIssue

PROMPT = """Write exactly one question from the supplied data without commentary.
Use this format: Which values for <answer item names joined with and> satisfy these conditions: <clauses separated by semicolons>?
For a relation, use <subject> has "<predicate label>" value <object>.
For a class, use <item> is of type "<class label>". For an input, use <item> is the value "<input label>".
For an effective RDF guard, use <item> satisfies RDF condition "<kind:value>".
Replace every placeholder using the data. Use the ordered answer items, every relation in its original direction, explicit types and the same item name for every shared variable.
Use only supplied labels. Do not assert that a match exists or guess any values.
"""

class ControlledBackend:
    name = "controlled-english-v1"

    def generate(self, payload, *, seed, variant):
        try:
            sentence = render(payload["frame"], payload["lexical_context"], variant=variant)
        except ParseIssue as error:
            return {"status": "unsupported", "reason": str(error), "text": None}
        return {"status": "generated", "text": sentence}


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class OllamaBackend:
    def __init__(self, model, *, endpoint="http://127.0.0.1:11434", max_tokens=192,
                 temperature=0.2, timeout=90):
        url = urlsplit(endpoint)
        if (url.scheme != "http" or url.hostname not in ("127.0.0.1", "::1")
                or url.username or url.password or url.path or url.query or url.fragment):
            raise ValueError("Ollama must be an HTTP loopback origin")
        if type(max_tokens) is not int or max_tokens < 1:
            raise ValueError("max_tokens must be a positive integer")
        if not 0 <= temperature <= 2 or timeout <= 0:
            raise ValueError("Invalid temperature or timeout")
        self.name = "ollama:" + model
        self.model, self.endpoint = model, endpoint
        self.max_tokens, self.temperature, self.timeout = max_tokens, temperature, timeout
        self.opener = build_opener(ProxyHandler({}), _NoRedirect())
        self.revision = None

    def _request(self, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        request = Request(self.endpoint + path, data=data, headers={"Content-Type": "application/json"})
        with self.opener.open(request, timeout=self.timeout) as response:
            return json.load(response)

    def verify_local(self):
        offered = self._request("/api/tags").get("models", [])
        row = next((m for m in offered if self.model in (m.get("model"), m.get("name"))), None)
        if row is None:
            raise ValueError("Configured model is absent from the local Ollama inventory")
        self.revision = row.get("digest")
        return row

    def generate(self, payload, *, seed, variant):
        prompt = PROMPT + "\n" + json.dumps(payload, ensure_ascii=False, sort_keys=True)
        options = {"num_predict": self.max_tokens, "temperature": self.temperature, "seed": seed}
        trace = {"prompt": prompt, "prompt_version": "controlled-qa-v2", "parameters": options}
        try:
            if self.revision is None:
                self.verify_local()
            result = self._request("/api/generate", {"model": self.model, "prompt": prompt,
                                                   "stream": False, "options": options, "keep_alive": "5m"})
        except (URLError, OSError, ValueError) as error:
            return {**trace, "status": "blocked", "reason": str(error), "text": None}
        raw = result.get("response", "")
        return {**trace, "status": "generated" if raw.strip() else "unsupported", "text": raw.strip() or None,
                "raw_output": raw, "model_revision": self.revision,
                "telemetry": {key: result[key] for key in ("eval_count", "prompt_eval_count", "total_duration",
                                                          "done_reason") if key in result}}
