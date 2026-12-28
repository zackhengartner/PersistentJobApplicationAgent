# Application agent contract

The synchronous `ApplicationAgent` protocol takes a versioned `AgentContext` and returns an untrusted structured proposal. The harness alone resolves actual profile values, checks the live observation, and executes approved browser actions.

## Mapping capabilities

`map_fields`, `request_user_input`, and `no_action` are the only available proposal types in version 1. An observation contains generated field IDs, labels, control types, required flags and a bounded list of permitted fact keys. The agent does not receive applicant values, browser handles, raw HTML, document paths or credentials.

The initial alias catalog permits alternate contact labels such as `Given name`, `Family name`, `Surname` and `E-mail address`. It intentionally abstains on arbitrary screening questions or aliases outside the catalog. Both the decision parser and the browser gateway verify the current field and permitted fact reference. A proposal never authorizes a tool outside the permitted stage.

## A custom Python agent

```python
from job_agent.agents import AgentContext, ApplicationAgent


class MyAgent:
    def decide(self, context: AgentContext) -> object:
        bindings = [
            {"field_id": field.field_id, "profile_key": field.candidate_fact_keys[0]}
            for field in context.fields
            if len(field.candidate_fact_keys) == 1
        ]
        base = {"schema_version": 1, "observation_id": context.observation_id}
        if not bindings:
            return {**base, "tool_name": "no_action"}
        return {**base, "tool_name": "map_fields", "arguments": {"bindings": bindings}}


agent: ApplicationAgent = MyAgent()
```

Pass `agent` into `build_workflow(gateway, profile, agent=agent)` to run the same authorization and verification path as the deterministic harness. A failed proposal consumes a limited retry budget and leaves the unresolved field awaiting input.

## Local model provider

The Ollama adapter calls a loopback server with the documented `/api/tags` and `/api/chat` endpoints. It checks that the explicitly requested tag identifies a locally installed GGUF model, rejects cloud models, requests bounded structured output, and does not give the provider any executable tools. Model output is validated again by the contract and gateway.

The transport has been tested against an owned mock HTTP server. Testing the actual model and GPU requires an installed local runtime and models. No hosted provider is configured.

References: [Ollama chat API](https://docs.ollama.com/api/chat), [structured outputs](https://docs.ollama.com/capabilities/structured-outputs), and [running model metrics](https://docs.ollama.com/api/ps).
