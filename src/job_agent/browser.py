import re
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import Page

from job_agent.answers import ApprovedAnswer
from job_agent.documents import load_document
from job_agent.mapping import Binding, FieldObservation, map_field
from job_agent.profile import ApplicantProfile


class StaleObservationError(ValueError):
    """Current controls no longer match the observation used to plan an action."""


def origin(url: str) -> tuple[str, str, int | None]:
    parsed = urlsplit(url)
    if parsed.scheme != "http" or parsed.hostname not in {"localhost", "127.0.0.1"}:
        raise ValueError("Phase 0 supports explicitly supplied loopback fixture URLs only")
    if parsed.username or parsed.password:
        raise ValueError("Credentials in URLs are prohibited")
    return parsed.scheme, parsed.hostname, parsed.port or 80


class FixtureGateway:
    name = "generic-fixture"

    @staticmethod
    def matches(url: str) -> bool:
        try:
            origin(url)
        except ValueError:
            return False
        return True

    def __init__(self, page: Page, approved_url: str, profile: ApplicantProfile,
                 document_root: Path | None = None, approved_answers: tuple[ApprovedAnswer, ...] = ()):
        self.page = page
        self.approved_origin = origin(approved_url)
        self.profile = profile
        self.document_root = document_root
        self.approved_answers = approved_answers
        self.stage = "OBSERVE"

    def map_binding(self, field: FieldObservation) -> Binding | None:
        return map_field(field, self.profile, self.document_root is not None, self.approved_answers)

    def current_step(self) -> str:
        self.check_origin()
        steps = [step for step in self.page.locator("[data-harness-step]").all() if step.is_visible()]
        if not self.page.locator("[data-harness-step]").count():
            return "form"
        if len(steps) != 1:
            raise ValueError("Expected exactly one visible application step")
        name = steps[0].get_attribute("data-harness-step")
        if not name:
            raise ValueError("Application step is missing an identifier")
        return name

    def at_review(self) -> bool:
        return any(control.is_visible() for control in self.page.locator("[data-harness-review]").all())

    def next_available(self) -> bool:
        return self.is_multistep() and any(control.is_visible() for control in self.page.locator("button[data-harness-next]").all())

    def is_multistep(self) -> bool:
        return bool(self.page.locator("[data-harness-step]").count())

    def begin_execution(self) -> None:
        if self.stage != "OBSERVE":
            raise ValueError("Execution requires an observed application")
        self.check_origin()
        self.stage = "EXECUTE"

    def check_origin(self) -> None:
        if origin(self.page.url) != self.approved_origin:
            raise ValueError("Unexpected browser origin")

    def observe(self, include_completed: bool = False) -> list[FieldObservation]:
        self.check_origin()
        fields = []
        for control in self.page.locator("form input, form select, form textarea").all():
            if not control.is_enabled() or (not include_completed and not control.is_visible()):
                continue
            data = control.evaluate("""element => ({
                label: (element.getAttribute('aria-label') || Array.from(element.labels || []).map(label => label.innerText).join(' ')).trim(),
                kind: element.type,
                required: element.required || element.getAttribute('aria-required') === 'true',
                has_value: element.type === 'checkbox' || element.type === 'radio' ? element.checked : Boolean(element.value),
                options: Array.from(element.options || []).filter(option => !option.disabled && option.value).map(option => option.label),
                field_id: /^[A-Za-z][A-Za-z0-9_-]*$/.test(element.id) ? element.id : null,
                step_id: element.closest('[data-harness-step]')?.dataset.harnessStep || 'form',
                record_kind: element.closest('[data-record-kind]')?.dataset.recordKind || null,
                record_id: element.closest('[data-record-id]')?.dataset.recordId || null
            })""")
            if data["kind"] == "hidden":
                continue
            fields.append(FieldObservation.model_validate(data))
        return fields

    def _control(self, binding: Binding):
        if binding.field_id and re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", binding.field_id):
            return self.page.locator(f"#{binding.field_id}")
        return self.page.get_by_label(binding.label, exact=True)

    def fill(self, binding: Binding) -> None:
        if self.stage != "EXECUTE":
            raise ValueError("Field writes are permitted only during execution")
        self.check_origin()
        fields = [field for field in self.observe() if field.label == binding.label and
                  field.field_id == binding.field_id and field.step_id == binding.step_id]
        if len(fields) != 1:
            raise StaleObservationError("Binding does not match a current verified profile fact")
        if self.map_binding(fields[0]) != binding:
            raise ValueError("Binding does not match a current verified profile fact")
        control = self._control(binding)
        if control.count() != 1 or not control.is_visible() or not control.is_enabled():
            raise StaleObservationError(f"Ambiguous or unavailable field: {binding.label}")
        if control.evaluate("element => element.type") != binding.kind:
            raise ValueError("Unsupported control")
        if binding.kind == "file":
            self._upload(control, binding)
        else:
            if not control.is_editable():
                raise ValueError("Field is read-only")
            if control.input_value():
                if self._read_value(control, binding) != binding.value:
                    raise ValueError(f"Existing value conflicts with profile: {binding.label}")
            elif binding.kind == "select-one":
                control.select_option(label=binding.value)
            else:
                control.fill(binding.value)
        if self._read_value(control, binding) != binding.value:
            raise ValueError(f"Read-back mismatch: {binding.label}")

    def _document_metadata(self, binding: Binding):
        return next(doc for doc in self.profile.documents if doc.id == binding.value)

    def _upload(self, control, binding: Binding) -> None:
        if self.document_root is None:
            raise ValueError("Document root must be explicitly approved")
        if control.evaluate("element => element.files.length"):
            if self._read_value(control, binding) == binding.value:
                return
            raise ValueError("Existing uploaded file requires manual review")
        document = self._document_metadata(binding)
        name, content = load_document(document, self.document_root)
        control.set_input_files({"name": name, "mimeType": "application/pdf", "buffer": content})

    def _read_value(self, control, binding: Binding) -> str:
        if binding.kind == "file":
            document = self._document_metadata(binding)
            actual_hash = control.evaluate("""async element => {
                if (element.files.length !== 1) return null;
                const bytes = await element.files[0].arrayBuffer();
                const digest = await crypto.subtle.digest('SHA-256', bytes);
                return Array.from(new Uint8Array(digest), x => x.toString(16).padStart(2, '0')).join('');
            }""")
            return document.id if actual_hash == document.sha256 else ""
        if binding.kind == "select-one":
            return control.evaluate("element => element.selectedOptions[0]?.label || ''")
        return control.input_value()

    def validate_current(self, bindings: list[Binding]) -> None:
        if self.stage != "EXECUTE":
            raise ValueError("Validation requires completed execution")
        self._verify(bindings)
        self.stage = "VALIDATED"

    def reobserve(self) -> None:
        if self.stage not in {"EXECUTE", "VALIDATED"}:
            raise ValueError("Re-observation requires an active execution")
        self.check_origin()
        self.stage = "OBSERVE"

    def advance(self) -> None:
        if self.stage != "VALIDATED":
            raise ValueError("Navigation requires verified fields")
        self.check_origin()
        if not self.is_multistep():
            raise ValueError("Navigation is only allowed for a known multistep fixture")
        step = self.current_step()
        buttons = [button for button in self.page.locator("button[data-harness-next]").all() if button.is_visible()]
        if len(buttons) != 1:
            raise ValueError("Expected exactly one authorized next button")
        button = buttons[0]
        expected = button.get_attribute("data-harness-next")
        targets = [element for element in self.page.locator("[data-harness-step]").all()
                   if element.get_attribute("data-harness-step") == expected and not element.is_visible()]
        button_step = button.evaluate("element => element.closest('[data-harness-step]')?.dataset.harnessStep")
        if (not expected or expected == step or len(targets) != 1 or button_step != step
                or button.get_attribute("type") != "button" or not button.is_enabled()):
            raise ValueError("Next control is not a safe fixture navigation button")
        url = self.page.url
        button.click()
        self.check_origin()
        if self.page.url != url or self.current_step() != expected:
            raise ValueError("Unexpected navigation after advancing fixture")
        self.stage = "OBSERVE"

    def review(self, bindings: list[Binding]) -> None:
        if self.stage != "VALIDATED" and not (self.stage == "OBSERVE" and self.at_review()):
            raise ValueError("Review requires completed validation")
        if self.is_multistep() and not self.at_review():
            raise ValueError("Multistep form has not reached its review screen")
        self._verify(bindings)
        self.stage = "REVIEW"

    def _verify(self, bindings: list[Binding]) -> None:
        self.check_origin()
        for binding in bindings:
            control = self._control(binding)
            if control.count() != 1:
                raise StaleObservationError(f"Review field is no longer unique: {binding.label}")
            if self._read_value(control, binding) != binding.value:
                raise ValueError(f"Review mismatch: {binding.label}")
            if not control.evaluate("element => element.validity.valid"):
                raise ValueError(f"Invalid value: {binding.label}")
