# Integrate DPDP Shield into an AI pipeline

Run Shield after assembling the final prompt and before calling the model provider. Include every text field that can reach the model, such as the message, conversation history, retrieved context, and tool results. Use the checked adapter or HTTP gateway when you control the dispatch boundary.

```mermaid
flowchart LR
  A[Application assembles model input] --> B[DPDP Shield]
  B -->|Redacted payload| C[Model provider]
  B -->|Check failed| D[Application returns a safe error]
```

## Python applications

```bash
python -m pip install 'dpdp-shield @ git+https://github.com/PRAJWAL-exe/dpdp-shield.git'
```

Put the provider client in the transport function. The adapter constructs the transport request from redacted text after every field passes. This runnable example captures the payload locally.

```python
from dpdp_shield import ShieldedModel, TextMessage


def provider_transport(checked_request):
    return [
        {"role": message.role, "content": message.content}
        for message in checked_request.messages
    ]


model = ShieldedModel(provider_transport)
payload = model.send([
    TextMessage("system", "Summarize the support ticket."),
    TextMessage("user", ("nanna aadhaar 20123", "45678. Order REF-2048.")),
    TextMessage("tool", "Payment ID fixture@upi"),
])
assert payload[1]["content"] == "nanna aadhaar [AADHAAR]. Order REF-2048."
assert payload[2]["content"] == "Payment ID [UPI_ID]"
```

For a real provider, serialize the checked request to its API inside `provider_transport` and return the provider response. Trusted application code assigns roles. Supply contiguous pieces of one logical text field as a tuple so they are checked together. If you concatenate fields into one prompt string, build that string before passing it to Shield.

On `ShieldError`, map the error code to your application's response and stop that model attempt. Retry through `send()` so the input is checked again. Keep any model fallback behind the same boundary. For a standalone string that is going to a local sink, call `redact_text(text).text`. Keep `FilterResult.spans` and any debug views inside the application boundary.

## HTTP gateway

Use the gateway when your application runs in another language or needs a separate, authenticated model boundary.

```bash
python -m pip install 'dpdp-shield[server] @ git+https://github.com/PRAJWAL-exe/dpdp-shield.git'
DPDP_GATEWAY_TOKEN=local-demo-token-for-dpdp-shield dpdp-shield-serve --demo
```

In a second terminal, send a synthetic request. Demo mode returns exactly what the model transport would see.

```bash
curl --fail-with-body http://127.0.0.1:8080/v1/chat \
  -H 'Authorization: Bearer local-demo-token-for-dpdp-shield' \
  -H 'Content-Type: application/json' \
  --data-binary '{"messages":[{"role":"user","content":["nanna aadhaar 20123","45678. Order REF-2048."]}]}'
```

```json
{"text":"nanna aadhaar [AADHAAR]. Order REF-2048."}
```

Send exactly `{"messages":[{"role":"user","content":"…"}]}`. Each `content` can also be an array of text fragments that belong to that field. The service joins those fragments before scanning. Supported roles are `system`, `developer`, `user`, `assistant`, and `tool`. The OpenAI transport maps tool results to user-role context. The app supplies any history it wants the model to see.

| Status | Application behavior |
|---|---|
| `200` | Use the returned `text`. In live mode, this is the model response. |
| `401` | Check the gateway bearer credential. |
| `413`, `415`, `422` | Reduce the payload or correct the input format. |
| `502`, `503` | Apply the app's retry policy at the gateway. An ambiguous upstream failure can result in a second completion if retried. |

For live requests, configure `DPDP_GATEWAY_TOKEN`, `OPENAI_API_KEY`, and `DPDP_MODEL` on the gateway and start it without `--demo`. The gateway supports `DPDP_GATEWAY_TOKEN_FILE` and `OPENAI_API_KEY_FILE` for mounted secrets. The OpenAI request uses `store: false`. Review the selected provider project's data controls and retention settings. [OpenAI data controls](https://developers.openai.com/api/docs/guides/your-data)

## Shell and CI jobs

Check the filter and route behavior with synthetic data in CI. Keep any command that consumes a sanitized artifact after the successful exit of the filter.

```bash
set -eu
printf '%s\n' 'PAN AAAAA0000A. Order REF-2048.' > synthetic-input.txt
dpdp-shield synthetic-input.txt > checked.txt
grep -Fx 'PAN [PAN]. Order REF-2048.' checked.txt
```

If `dpdp-shield` rejects the input, the job fails before the next command. Treat `checked.txt` as a new artifact only after the check succeeds. Use fresh output paths or atomically promote a temporary file in long-running jobs so a failed run cannot replace a previous good artifact. For an application CI test, put a fake provider behind `ShieldedModel` and assert that it receives the expected masked payload. Test that an invalid input makes zero provider calls.

## Checks before production

- Put provider credentials and the external model route behind the gateway or the checked transport. Disable request-body and stack-local capture at the app, proxy, and gateway.
- Keep all model-bound text in the checked request. A filter applied only to the current user message leaves history and retrieved content outside that check.
- Use a pinned commit, versioned release, or container digest. Test updates against your own languages, identifier formats, near misses, workload, and failure behavior. The supplied evaluation is synthetic.
- Budget for 64 KiB per text field, 256 KiB per model request, 4,096 recognized candidate spans per field, and the cooperative scan deadline. Monitor aggregate gateway metrics for rejections and saturation. Review the [rollout runbook](../deploy/RELEASE.md) for isolation and rollback.

## Detection details

The filter normalizes digits and formatting in a matching copy, maps hits back to the original input, and replaces each detected span once. It uses an Aadhaar checksum as structural evidence and also protects some incomplete values labeled Aadhaar. PAN patterns use letter and digit structure. UPI matches use known handles, payment context, and recognized payment links. Phone checks combine numbering metadata with local cues. The [regional terms](../src/dpdp_shield/regional.py) provide context for Hindi, Kannada, Tamil, and Telugu.

To add an approved UPI handle in Python, create a new `Policy` with a new version and `DEFAULT_POLICY.upi_handles | {"examplehandle"}`. Pass it to `redact_text()` or `ShieldedModel`. The default handle list comes from [NPCI](https://www.npci.org.in/what-we-do/upi/faqs), [Google Pay](https://support.google.com/pay/india/answer/10331134?hl=en-GB), [PhonePe ICICI](https://www.phonepe.com/press/phonepe-partners-with-icici-bank-on-upi-multi-bank/), [PhonePe Axis](https://www.phonepe.com/press/phonepe-partners-with-axis-bank-on-upi-multi-bank/), [Paytm](https://paytm.com/company/upi-terms-and-conditions), and [SBI](https://sbi.co.in/documents/16012/263663/UPI%2BMerger%2BFAQs.pdf#page=1). Phone metadata comes from [Python phonenumbers](https://pypi.org/project/phonenumbers/9.0.46/).
