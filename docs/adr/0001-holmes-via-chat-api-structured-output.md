# Ask Holmes through /api/chat with a strict JSON schema

The HolmesGPT server has no Alertmanager webhook and no `/api/investigate` endpoint. Its general entry point is `POST /api/chat`, which takes a `response_format` JSON schema. lestrade sends the Alert Group as the `ask` and requires a strict schema: summary, root cause, suggested fix, confidence, Verdict and evidence for an Investigation, and a separate schema for a Verification. Holmes then returns the Report as a JSON string in `analysis`. A Report that fails the schema counts as a failed Investigation and produces a Fallback Notice. This couples lestrade to HolmesGPT's chat API and its structured-output support, so a move to another investigator, or a change to that API, means a new client. In return, lestrade never has to scrape sections out of free prose, and every Destination gets the same predictable message layout.

## Considered Options

- **Free-text `/api/chat` answer with prompted headings**: rejected because heading parsing breaks as soon as the model drifts, and the Verdict and confidence cannot be relied on for formatting or metrics.
- **Holmes's own alert integrations (Robusta / operator)**: rejected because they pull in the Robusta platform or operator CRDs, when the goal is a small receiver next to a plain Holmes deployment.
- **Calling an LLM directly, without Holmes**: rejected because Holmes supplies the toolsets (Kubernetes, logs, Prometheus) that make an Investigation more than a guess.
