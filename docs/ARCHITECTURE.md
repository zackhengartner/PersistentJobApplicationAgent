# Local application harness

## Current implementation

The CLI accepts a versioned applicant profile and an explicit loopback fixture URL. It can create a persistent application, prepare the draft through the Playwright adapter, pause for supported missing input, and open a hashed review record. Each application uses an isolated browser context and one LangGraph thread.

```mermaid
flowchart TD
    CLI[CLI] --> Store[(Application SQLite DB)]
    CLI --> Lock[Application OS lock]
    Lock --> Graph[LangGraph application workflow]
    Graph --> Observe[Observe visible form controls]
    Observe --> Plan[Resolve verified fact references]
    Plan --> Gateway[State-scoped browser gateway]
    Gateway --> Browser[Isolated Playwright Chromium]
    Gateway --> Verify[Read back values and verify documents]
    Verify --> Decision{Missing required fields?}
    Verify -->|Stale observation, within retry budget| Observe
    Verify -->|New conditional fields| Observe
    Decision -->|No, next form step| Observe
    Decision -->|Yes| Interrupt[Durable user interrupt]
    Interrupt -->|Scoped answer and resume| Observe
    Decision -->|No| Review[Hashed review artifact]
    Graph --> Checkpoints[(Checkpoint SQLite DB)]
    Gateway --> Store
    Review --> Store
```

The application database stores pinned profile revisions, domain state, action references, per-run status, requests and review artifacts. The checkpoint database stores workflow progress using the same application ID as its thread ID. Binding values are resolved again from verified local facts; graph state contains references and field observations. The browser holds the actual draft and must be re-observed when reopened.

## Lifecycle

| Status | Supported actions |
| --- | --- |
| CREATED | Run or cancel |
| RUNNING | Active worker owns the OS lock; explicit recovery after worker loss |
| WAITING_FOR_INPUT | Answer a supported request, resume with a fresh browser, or cancel |
| READY_FOR_REVIEW | Inspect stored verified review or cancel |
| WAITING_FOR_MANUAL_SUBMIT | Human manually operates the owned confirmation fixture; read-only outcome observation |
| SUBMITTED_CONFIRMED | Inspect verified local fixture receipt |
| SUBMISSION_UNCERTAIN | Inspect uncertain history; no automatic resubmission |
| NEEDS_REVIEW | Inspect invalidated review or cancel; create a new application for a new profile revision |
| CANCELLED | Inspect history |
| FAILED | Inspect status and error type |

On recovery the abandoned execution is marked interrupted, the original URL is reopened, and the application graph observes the fresh browser before it writes. The action journal distinguishes a new browser attempt from duplicate records within one attempt. User answers are scoped to a single application and remain separate from the canonical profile.

## Current security boundary

- The only adapter implemented is for controlled HTTP loopback fixtures. The CLI allows same-origin GET requests and blocks other routed requests.
- The gateway permits writes in the execution stage only and verifies the proposed field binding against the current observation and profile.
- Multi-step navigation requires a unique explicit fixture next button, verified fields, a known hidden target step and a non-submit button type. The workflow re-observes after navigation and verifies the accumulated draft again at the separate review screen.
- PDF file reads require an explicit approved root, a relative path contained by that root, a size/type check, and an approved content hash.
- User-supplied answers are currently supported for a missing phone number. Other required unknown fields stay pending for manual handling. Reusable approval requires an explicit separate action, exact question and URL scope, and current profile revision. Approvals can expire or be revoked, which invalidates dependent ready reviews.
- No browser operation for automatic submission is available. The review command displays the immutable local payload and its hash. The explicit manual handoff rebuilds the owned synthetic confirmation fixture, verifies the stored hash, enables its human-operated test button and reads the result. Unknown outcomes are recorded without retrying.
- Actual profile and review values are sensitive local data. The database and checkpoint files are stored under the local application data directory by default. At-rest encryption and OS-level permissions hardening are still planned.

Next integration milestones extend this boundary through tested multi-step fixtures, manual handoffs, safe recovery budgets, and eventually model- and ATS-specific integrations.
