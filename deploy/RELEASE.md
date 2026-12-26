# Staging and production rollout

This release adds an operator-controlled rollout in front of two independently enforcing gateways. The stable gateway handles traffic until the candidate is ready. An application on the internal network can reach the rollout service but has no route to either gateway or the provider. Direct access for operators stays on the separately controlled deployment network.

```mermaid
flowchart LR
    App[Protected application] --> Edge[Rollout service]
    Edge -->|Stable share| Stable[Stable Shield gateway]
    Edge -->|Candidate share| Candidate[Candidate Shield gateway]
    Stable --> Provider[Approved model provider]
    Candidate --> Provider
```

## Staging rehearsal

Install the server extra and run the local rehearsal. The loopback capture provider checks every serialized model request against the expected redacted text. The report contains aggregate evidence only.

```bash
uv sync --locked --extra server
uv run --locked --extra server python -m unittest discover -s tests -v
uv run --locked --extra server python deploy/rehearse.py --rps 8 --duration 5
```

The rehearsal starts the HTTP router, both Shield gateways and a capture provider. It evaluates the frozen holdout, measures scan timing, sends 4 KiB, 64 KiB and 256 KiB requests at the selected rate and at twice that rate, and exercises 0%, 5%, 25% and 100% candidate routing. The scanner-failure, oversize, provider-failure, rollback and emergency-stop drills verify whether the provider was called. The reference measurements and Docker checks are recorded in the [rehearsal report](evidence/local-rehearsal.json) and [container verification](evidence/container-verification.txt).

## GitHub releases

The [GitHub Actions workflow](../.github/workflows/verify-and-release.yml) runs the unit and integration suites on Python 3.11 and 3.13. It then builds the Docker image, runs the staging rehearsal and checks isolation and rollback on real Docker networks. Every workflow run uploads the aggregate evidence. Shared GitHub runners record scan timings. Use a worker representative of the adopter's deployment to enforce the hardware-dependent latency budget.

Push a version tag matching `pyproject.toml`, such as `v0.3.0`, to run packaging and publish the tested Linux AMD64 image to GHCR. The publishing job receives the archive of the image verified by staging. It records the published digest in the job summary. The wheel and source distribution are downloadable workflow artifacts. Repository permissions control whether the GitHub token may publish a package and who may pull it. [GitHub Packages workflow permissions](https://docs.github.com/en/packages/managing-github-packages-using-github-actions-workflows/publishing-and-installing-a-package-with-github-actions)

Repeat the checks against the adopter's staging workflow before the pilot. Use the adopter's measured traffic mix and forecast peak, including history, context and large payloads. Verify the app's direct provider path is unavailable and that trusted ingress, the app and the provider integration omit raw payloads from telemetry. Record the approved provider project, model and retention configuration in the release record. [Phase II integration and provider data controls](README.md#integrate-a-provider)

## Deploy the reference topology

The Docker reference uses two private bridges and a separate provider-egress network. Attach the protected application only to the `app_only` network from [compose.rollout.yaml](compose.rollout.yaml). From that network, `http://gateway:8080/v1/chat` reaches the rollout service. Only the stable and candidate containers have the provider credential and external connectivity. The rollout service has the internal bearer token. Keep the existing application ingress or service mesh responsible for transport security where traffic crosses hosts.

Set `DPDP_STABLE_IMAGE` and `DPDP_CANDIDATE_IMAGE` to verified image digests. Use `DPDP_ROLLOUT_IMAGE` for the pinned image containing the rollout controller. Provide `DPDP_GATEWAY_TOKEN`, `OPENAI_API_KEY` and `DPDP_MODEL` through the deployment configuration. The rollout service mounts a Docker-managed state volume read-only. The network-disabled operator container is the writer. Keep the rollback image and its verified configuration available throughout the rollout. For a first deploy, validate the initial enforcing image as stable in staging before routing production traffic. [Docker volumes](https://docs.docker.com/engine/storage/volumes/)

```bash
docker compose -f deploy/compose.rollout.yaml up -d
docker compose -f deploy/compose.rollout.yaml --profile verify run --rm isolation-check
docker compose -f deploy/compose.rollout.yaml --profile ops run --rm controller status
```

A missing, unreadable or invalid stage keeps chat blocked. The health endpoint reports liveness. Authenticated `GET /release/status` shows the active stage, outcomes by gateway, and rejections before a gateway was called. On the gateway-only network, each gateway's authenticated `GET /metrics` shows scan rejects, redactions, provider attempts and latency buckets. Connect these to the adopter's existing monitoring so the service owner can observe canary health independently of stable.

## Promote, pause or roll back

1. At staging sign-off, record the verified image digests, policy version, approved provider controls, protected routes and egress probe results. Set `stable` when the production owner authorizes traffic through the enforcing stable gateway.
2. Advance to `5`, `25` and `100` in order. At each stage verify the negotiated pilot traffic, phase-specific synthetic checks, observed route distribution, block rates and latency. Host the stable and candidate versions together until rollback is no longer required. Compare aggregate counters over an agreed observation window. Candidate errors go back to the caller from the selected request path and are visible in the release counters.
3. On regression, set the stage to `stable` to route new requests to the verified stable version. Verify stable enforcement with a synthetic request and record the rollback. Set the stage to `blocked` if either the egress boundary or the stable deployment is in doubt. The control file is replaced atomically. Requests already sent may still finish. For an active exposure, stop the affected gateway egress and follow the incident procedure in the delivery plan. [Incident handling](../PLAN.md#5-delivery-schedule)

```bash
docker compose -f deploy/compose.rollout.yaml --profile ops run --rm controller stage stable
# After each observation and approval, run one of: stage 5, stage 25, stage 100.
# Emergency stop: stage blocked. Rollback to an enforcing stable version: stage stable.
```

## Release evidence and ownership

| Gate | Evidence to record |
|---|---|
| Staging quality and performance | Frozen corpus fingerprint, representative workload results at forecast and twice peak, payload-capture result, policy version and image digests |
| Provider and retention review | Approved provider project/model, credential location, retention and access configuration, Privacy/Legal owner decision |
| Deployment and incident controls | Protected route inventory, app-network isolation, alerts and on-call ownership, scanner/provider failure drills and enforcing rollback proof |
| Pilot and readiness | Routing observations at each stage, service owner approval, readiness review and enforcement check at the milestone |

The local evidence covers the synthetic reference deployment. Live staging, production activation and organizational sign-offs happen in the adopter's environment. See the [delivery schedule](../PLAN.md#5-delivery-schedule).
