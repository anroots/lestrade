# Glossary

The shared language of lestrade. Use these terms, with their capitalisation, in code, docs and messages.

## Language

**Alert**:
A single alert as Alertmanager reports it, identified by its fingerprint. It is either firing or resolved.
_Avoid_: Event, incident, issue

**Alert Group**:
The set of Alerts that Alertmanager delivers together in one notification, as its grouping rules decide. It is the unit lestrade works on, and it is firing if any of its Alerts is firing.
_Avoid_: Batch, payload (when meaning the domain concept), notification

**Investigation**:
Holmes examining a firing Alert Group to explain what is wrong and how to fix it. Each Alert Group that lestrade accepts gets exactly one Investigation.
_Avoid_: Triage, analysis, diagnosis, run

**Verification**:
Holmes examining a resolved Alert Group to explain how the system stabilised and whether risk remains.
_Avoid_: Post-mortem, recovery check, resolved investigation

**Report**:
The structured result of an Investigation or a Verification, as Holmes returns it and lestrade sends it on.
_Avoid_: Triage, analysis, finding, verdict (a Verdict is one field of a Report)

**Verdict**:
Holmes's judgement of whether an Alert Group needs a human: actionable, transient or noise.
_Avoid_: Severity, priority

**Route**:
A named destination set that Alertmanager chooses by sending to that Route's address. Each Route decides where Reports go and how resolved Alert Groups are treated.
_Avoid_: Receiver (that is Alertmanager's term for the sender side), channel, target

**Destination**:
One place a Route delivers messages to, expressed as an Apprise URI.
_Avoid_: Target, sink, channel, endpoint

**Resolved Mode**:
How a Route treats a resolved Alert Group: skip it, notify without asking Holmes, or verify it with Holmes.
_Avoid_: Resolve policy, send_resolved (that is Alertmanager's own switch)

**Fallback Notice**:
The message sent to a Route's Destinations in place of a Report when Holmes could not produce one. It carries the Alert Group's summary and the reason the Investigation or Verification failed.
_Avoid_: Error message, failure report

**Duplicate**:
An Alert Group that lestrade has already accepted for the same Route and status within the dedup window. lestrade acknowledges it and does nothing else.
_Avoid_: Repeat, re-notification (a re-notification after the window is not a Duplicate and is investigated again)
