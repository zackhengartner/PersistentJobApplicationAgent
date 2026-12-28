from urllib.parse import urlsplit

from playwright.sync_api import Page

from job_agent.mapping import Binding, FieldObservation


def origin(url: str) -> tuple[str, str, int | None]:
    parsed = urlsplit(url)
    if parsed.scheme != "http" or parsed.hostname not in {"localhost", "127.0.0.1"}:
        raise ValueError("Phase 0 supports explicitly supplied loopback fixture URLs only")
    if parsed.username or parsed.password:
        raise ValueError("Credentials in URLs are prohibited")
    return parsed.scheme, parsed.hostname, parsed.port or 80


class FixtureGateway:
    def __init__(self, page: Page, approved_url: str):
        self.page = page
        self.approved_origin = origin(approved_url)

    def check_origin(self) -> None:
        if origin(self.page.url) != self.approved_origin:
            raise ValueError("Unexpected browser origin")

    def observe(self) -> list[FieldObservation]:
        self.check_origin()
        fields = []
        for control in self.page.locator("form input, form select, form textarea").all():
            if not control.is_visible() or not control.is_enabled():
                continue
            data = control.evaluate("""element => ({
                label: Array.from(element.labels || []).map(label => label.innerText).join(' ').trim(),
                kind: element.type,
                required: element.required
            })""")
            fields.append(FieldObservation.model_validate(data))
        return fields

    def fill(self, binding: Binding) -> None:
        self.check_origin()
        control = self.page.get_by_label(binding.label, exact=True)
        if control.count() != 1 or not control.is_visible() or not control.is_editable():
            raise ValueError(f"Ambiguous or unavailable field: {binding.label}")
        if control.evaluate("element => element.type") not in {"text", "email", "tel"}:
            raise ValueError("Unsupported control")
        control.fill(binding.value)
        if control.input_value() != binding.value:
            raise ValueError(f"Read-back mismatch: {binding.label}")

    def review(self, bindings: list[Binding]) -> None:
        self.check_origin()
        for binding in bindings:
            control = self.page.get_by_label(binding.label, exact=True)
            if control.count() != 1 or control.input_value() != binding.value:
                raise ValueError(f"Review mismatch: {binding.label}")
            if not control.evaluate("element => element.validity.valid"):
                raise ValueError(f"Invalid value: {binding.label}")
