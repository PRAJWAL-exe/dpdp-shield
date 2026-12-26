# DPDP Shield implementation plan

**Status** Proposed · 26 December 2026

**Production target** 16 April 2027 · **Readiness review** 30 April 2027 · **DPDP milestone** 13 May 2027

DPDP Shield will replace Aadhaar numbers, PANs, UPI IDs and phone numbers with typed placeholders before an integrated application sends text to an AI provider. Start with one server-side, text-only workflow and a deterministic in-process filter. Put the model credentials behind a single checked outbound adapter. If the filter cannot finish checking a request, the adapter blocks the call and the application asks the user to retry or use an approved alternative workflow.

## 1. Scope and deadline

The Gazette notification dated 13 November 2025 sets an 18-month commencement period for Rules 3, 5–16, 22 and 23. The corresponding Act phase includes Section 8, and the Government confirmed 13 May 2027. The December 2025 corrigendum corrected the wording of the publication reference. [Final DPDP Rules, G.S.R. 846(E)](https://www.meity.gov.in/static/uploads/2025/11/53450e6e5dc0bfa85ebd78686cadad39.pdf#page=24) · [Act commencement, G.S.R. 843(E)](https://www.meity.gov.in/static/uploads/2025/11/c56ceae6c383460ca69577428d36828b.pdf#page=2) · [Corrigendum, G.S.R. 892(E)](https://www.meity.gov.in/static/uploads/2025/12/3c7ebbae0e5456f493f486e6845df86b.pdf) · [Government confirmation](https://www.pib.gov.in/PressReleasePage.aspx?PRID=2336151&lang=1&reg=48)

| Decision | Proposed v1 scope |
|---|---|
| First integration | One server-side text workflow. Inventory every path that workflow uses to send text externally, including history and retries. |
| Language | Formatted values with Unicode decimal digits in any surrounding language. English, Romanized Hindi, Hindi, Kannada, Tamil and Telugu for contextual labels, mixed scripts and common digit-by-digit spelling under a strong label. |
| Phone coverage | Indian mobiles, Indian landlines with STD code and international numbers with explicit dialing prefixes. Use strong phone context for ambiguous landlines, masked numbers and extensions. |
| Redaction | Replace the whole identifier with `[AADHAAR]`, `[PAN]`, `[UPI_ID]` or `[PHONE]`. Use `[REDACTED]` where entity types conflict and a precise label is unreliable. |
| Release boundaries | Attachments, OCR, voice, QR images, names, addresses, ordinary emails, Aadhaar VID/EID, OTPs and other identifiers need separate controls. Reject unsupported content types on the guarded model route. Coverage for fragments across independent messages or arbitrary encodings requires separate validation. |

The service handles raw text inside the application's trust boundary. Assign Privacy/Legal ownership for lawful processing, provider terms and retention in January. Rule 6 includes masking among several safeguards and addresses access controls, logs, monitoring and processor arrangements. Review Rule 6(1)(e) and Rule 8(3) with the Seventh Schedule to decide which records require retention, in which approved system, with what access and erasure schedule. The filter itself keeps no raw prompt store or payload logs. Any retention required for the originating workflow needs an explicit, access-controlled design. Review Aadhaar-specific sharing restrictions for the integration separately. [DPDP Act, Section 8](https://www.indiacode.nic.in/bitstream/123456789/22037/1/a2023-22.pdf#page=10) · [DPDP Rules 6–8](https://www.meity.gov.in/static/uploads/2025/11/53450e6e5dc0bfa85ebd78686cadad39.pdf#page=26) · [Aadhaar Act, Section 29](https://uidai.gov.in/en/aadhaar-act)

## 2. Put the filter at the model boundary

```mermaid
flowchart LR
    A[Incoming message, history and retrieved text] --> B[Assemble and validate supported model payload]
    B --> C[DPDP Shield]
    C -->|Complete| D[Checked model adapter]
    C -->|Rejected or unavailable| E[Local response, no provider request]
    D --> F[AI provider]
    C --> G[Aggregate operational metrics]
```

- **Core.** Start with a Python package using standard-library text handling and pinned libphonenumber-compatible metadata. Expose a synchronous `redact_text(text, policy)` function and a local CLI for synthetic examples and regression fixtures. With an empty repo, Python is a proposed starting point. Confirm the adopter's runtime in January and keep the core in the same process as the first integration when practical. A separate network service adds another raw-text hop and an availability dependency. [Google libphonenumber](https://github.com/google/libphonenumber)
- **Contract.** A successful result carries sanitized text, entity-type counts and a policy version. The internal result can also record a safe rule code and half-open Unicode code-point spans for fixture assertions. The provider adapter receives only the sanitized document, with no offsets, raw snippets, matches, last-four digits, hashes or reversible mappings. Fixed placeholders intentionally avoid linking two appearances of the same identifier. Return typed errors such as `INPUT_TOO_LARGE`, `UNSUPPORTED_CONTENT` and `SANITIZATION_FAILED` with no text echo.
- **Payload coverage.** Allowlist supported fields and types. Scan user messages, historical turns, retrieved snippets, tool results, templated dynamic values and any other text in the payload. Reassemble streaming chunks and adjacent fragments belonging to the same logical text before scanning. If the serializer combines fields into one text value, scan the combined value. Scan the expanded model input before creating the outbound request. Route chat, embedding, tool follow-up and provider fallback requests used by the first workflow through the same adapter. Unsupported paths stay disabled for that workflow.
- **Enforcement.** Make the checked adapter the only path with provider credentials and provider egress for the protected workflow. Disable body capture on HTTP middleware, tracing, error reporting and SDKs at ingress and egress. Retries may reuse the already sanitized request when its content and policy version still match. Regeneration and policy changes run through the filter again. On saturation, overflow, invalid policy or internal error, send zero bytes to the provider. Streaming the model's response can begin once the entire input has cleared the filter.

## 3. Detect on normalized text and redact the original spans

1. **Decode and bound the input.** Require well-formed Unicode and reject inputs or assembled payloads above a configurable byte limit. Start at 64 KiB per logical text value and 256 KiB total text per model request. Cap scanning work and candidate counts. Reject the whole request when processing a supported payload cannot complete within those limits.
2. **Build a normalized matching view with source offsets.** Map Unicode decimal digits to ASCII, fold full-width characters and relevant dashes and spaces, handle case folding for labels, and tolerate zero-width and bidirectional format controls inside candidates. Track the original source interval for each normalized unit, including normalization expansions. Retain whitespace and punctuation as boundaries, then let each recognizer accept its own bounded separators. Preserve original text outside replacement spans. Handle encoded destinations in recognized text wrappers, such as the `pa` parameter in a `upi://pay` link, with a bounded parser that can map to the source or replace the entire link. Reject malformed supported wrappers when safe parsing and replacement are impossible.
3. **Find candidates and score evidence.** Use bounded scanners or simple regular expressions with explicit Unicode-aware boundaries. Match ordinary formats without labels. For less structured text, use a short, clause-bounded cue window with terms such as `aadhaar`, `aadhar`, `आधार`, `PAN`, `पैन`, `UPI`, `VPA`, `mobile`, `WhatsApp`, `mera number`, `मोबाइल` and `फ़ोन`. Handle targeted spelling and OCR-like substitutions only with credible context. Keep rule IDs and thresholds in a reviewed, versioned policy. Run the filter without outbound lookups.
4. **Resolve span conflicts before replacement.** A recognized UPI ID consumes its entire prefix and suffix, including any phone, Aadhaar-like or PAN-like substring. An explicit phone dial prefix combined with a valid phone parse or a direct label helps disambiguate overlapping numeric candidates. Merge genuinely intersecting sensitive spans so no suffix remains exposed. Keep adjacent identifiers separate when a boundary can be established. Use a generic placeholder when the merged type is unclear. Rebuild once from the original source intervals and test that filtering the result again produces identical text.

### Detector policy

| Entity | Redact with strong structural evidence | Recall and precision rules |
|---|---|---|
| Aadhaar | Find 12 ASCII or normalized decimal digits, contiguous or grouped with common separators. Use Verhoeff and known format constraints as positive evidence, alongside chunk boundaries. | A nearby Aadhaar cue can justify redaction even with a failed checksum, masked form or common copy error. Avoid taking a 12-digit window from a longer uninterrupted run. Test collision cases with UTRs, order IDs and phone numbers with dialing codes. [UIDAI Aadhaar definition](https://uidai.gov.in/en/glossary) · [UIDAI checksum reference](https://www.uidai.gov.in/images/46Circular_for_Implementation_of_Virtual_ID_UID_Token_and_Limited_KYC_0001_compressed.pdf#page=2) · [UIDAI masked Aadhaar](https://www.uidai.gov.in/en/aadhaar-online-services) |
| PAN | Detect the five-letter, four-digit, one-letter structure, case-insensitively, with boundaries and bounded grouping. | Use the fourth-character holder type and published numeric range to raise confidence. Redact plausible malformed or masked values in clear PAN context. Test an independent set of coupon, SKU and document codes before tuning. [Income Tax Department PAN structure](https://www.incometaxindia.gov.in/documents/d/guest/1-permanent-account-number-pan-pdf#page=2) |
| UPI ID | Find a payment-address-shaped token with evidence from a locally versioned provider handle list, a UPI link destination or nearby UPI/payment language. | Redact plausible unknown handles in clear UPI context. Support spaced `@` and `[at]` forms with a known handle or explicit UPI cue. Preserve ordinary email for this detector unless stronger payment evidence applies. Redact the entire VPA when it qualifies. Validate handle additions against payment-provider documentation and track their source. [NPCI UPI ID format](https://www.npci.org.in/uploads/BHIM_UPI_Guidelines_2026_012a0b1bce.pdf#page=43) |
| Phone | Detect plausible Indian mobiles, `+91`/`0091` and national trunk forms, STD landlines, and explicit international numbers. Use numbering metadata and consume a recognized extension with its number. | Treat library validity as a signal for the number pattern. Strong cues such as `call karo` or `WhatsApp pe` can justify redacting possible numbers, masked forms or spoken digits. Use payment amounts, dates and labeled reference fields as negative evidence for ambiguous candidates, with precedence for direct phone labels. [libphonenumber validation behavior](https://github.com/google/libphonenumber/blob/master/FAQ.md) |

For ambiguous matches, redact when a candidate of the right shape has a strong local cue. Preserve incidental values when structural evidence is weak and the neighboring context identifies a different field. Keep the conservative default consistent across callers and require regression tests and policy review for any relaxation.

**Illustrative fixture**

```text
Input   Aadhaar XXXX XXXX १२३४, PAN AAAAA0000A, UPI shield.test [at] testvpa,
        WhatsApp +91 9XXXX 12345. Order REF-2048, total ₹499.
Output  Aadhaar [AADHAAR], PAN [PAN], UPI [UPI_ID],
        WhatsApp [PHONE]. Order REF-2048, total ₹499.
```

## 4. Release gates and how to measure them

Build a synthetic corpus of support chats, pasted forms and payment conversations. Label original spans, entity type, format and expected handling of neighboring text. Generate plausible shapes offline and treat format-valid fixtures as potentially assignable. Keep them in restricted test execution and use a stub provider. Use masked or deliberately invalid examples in docs. Keep the tuning and evaluation sets disjoint by base identifier and sentence template. Preserve a frozen holdout and add regression cases when misses are found. Use governed, minimized domain samples for calibration only if synthetic distributions leave a measurable gap and Privacy approves a review process.

| Gate | Proposed initial acceptance criterion |
|---|---|
| Recall | 100% on a curated must-redact suite. At least 99.5% full-span recall per entity on the held-out supported corpus, with at least 1,000 positives per entity and 200 examples in each high-risk applicable slice. Require at least 99% per high-risk slice. Report counts and 95% intervals. Partial redaction counts as a miss. |
| Precision and usability | At least 98% precision per entity on a separate held-out mixed and near-miss set with representative negatives. Report exact-span precision, false redactions per 1,000 clean messages, and per-slice results for dates, orders, UTRs, amounts, codes and emails. Manually inspect whitespace loss and user intent in sanitized conversations. |
| Data-path isolation | Zero raw fixture values or sensitive fragments in captured provider requests, telemetry, errors, SDK diagnostics and retries across the end-to-end suite. Mock timeouts, policy failures and oversize input and assert zero provider requests. Verify direct provider access from the application route is denied. |
| Correctness under messy input | Test Unicode and original-span mapping with Devanagari digits, full-width characters, emoji, combining marks, zero-width controls and CRLF. Cover labels in both Hindi scripts, code-switching, masked identifiers, unfamiliar UPI handles, overlapping numeric spans, repeated identifiers, adjacent identifiers and split transport chunks. Add property tests for idempotence and preservation outside replacement spans. |
| Performance | Initial budget on a documented production-equivalent worker at expected peak load is p95 ≤ 10 ms for a 4 KiB payload and p99 ≤ 50 ms at the 64 KiB text-value limit. Measure the full adapter at the 256 KiB request limit. Exercise long near-matches and separator-heavy input, then verify bounded time, memory and stable rejection under load. Measure end-to-end at forecast peak and 2× peak before rollout. |

Track aggregate redaction counts by entity and policy version, reject rates by safe error code, saturation, latency and provider calls by route. Use synthetic probes through the real adapter to alert on leakage or bypass. Production redaction counts alone cannot measure recall. Record route coverage, automated test results, holdout metrics, rollback evidence and owner sign-offs in the release evidence.

## 5. Delivery schedule

| Target date | Owner | Exit evidence |
|---|---|---|
| 15 Jan | Engineering lead, adopter, Privacy/Legal | Select the first workflow, inventory prompt paths and sinks, confirm runtime and load, accept scope and failure behavior, assign retention and incident owners. Draft the data-flow diagram and threat model. |
| 12 Feb | Core engineering | Ship the local filter and CLI for all four entity types. Verify span mapping, ambiguity handling and deterministic fixtures. Draft the adapter contract and holdout evaluation protocol. |
| 12 Mar | Integration, QA, Security | Wire the checked adapter and provider access controls. Run the first frozen holdout and full-path capture tests, including SDK diagnostics, replay and retry. Confirm safe rejection UX and no-body capture. |
| 2 Apr | SRE, Security, Privacy/Legal | Meet quality and load gates in staging. Drill provider exposure and scanner failure. Sign off on allowed provider settings, retention, access, and coverage for the pilot. |
| 16 Apr | Service owner and SRE | Complete an enforced pilot with internal traffic and staged rollout of 5%, 25%, then 100% of the protected workflow. At every stage, verify synthetic probes, block rates and latency. Keep traffic outside the pilot on its approved workflow. |
| 30 Apr | Engineering lead and Privacy/Legal | Review the control evidence, unresolved risks and official commencement notices. Sign off on the scoped workflow and leave 1–12 May for fixes and verification. |
| 13 May | Service owner and Privacy/Legal | Confirm the protected routes are enforced, alerts are staffed and compliance evidence is available. |

Rollback restores a previously verified enforcing version. If none can run safely, disable model access for the affected route. Treat a proven raw identifier at a provider or telemetry sink as an incident. Stop affected egress, preserve appropriate records under controlled access, assess scope and involve Privacy immediately. For applicable personal data breaches, prepare to notify affected Data Principals and the Board without delay and supply the Board's detailed update within 72 hours unless it allows an extension. [DPDP Rule 7](https://www.meity.gov.in/static/uploads/2025/11/53450e6e5dc0bfa85ebd78686cadad39.pdf#page=26)

## 6. First implementation slice

Start with the normalized view and source-offset mapping, the Aadhaar detector and one guarded model adapter using a stub provider. Demonstrate that `आधार` plus Devanagari digits split across transport chunks is fully redacted and that any filter failure yields zero outbound requests. Then add PAN, UPI and phone detectors against the same redaction contract and stub. This tests the hardest shared correctness constraint and the enforcement boundary before tuning four independent recognizers.
