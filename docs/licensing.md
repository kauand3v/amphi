# Licensing: decision needed from the owner

**Current situation (verified 24 Dec 2026):** no `LICENSE` file exists on any published
branch, and none was in the other copies on 16 Dec 2026 (the Cursor tree, the local rewrite,
the Copilot branch). `pyproject.toml` declares no license. Without a license, the default is
"all rights reserved": others may view the public GitHub repository but have no right to
use, modify or redistribute it, and outside contributions have no clear terms. No license
has been selected.

| | Proprietary | MIT | Apache 2.0 |
|---|---|---|---|
| Others may use, modify, redistribute | Only under terms K3V Labs grants | Yes, with notice | Yes, with notice and change statements |
| Commercial use by others, including competitors | No (unless licensed) | Yes | Yes |
| Patent grant from contributors | Via contracts only | None explicit | Explicit grant, terminated if the licensee sues |
| Trademark ("Amphi", "K3V Labs") | Controlled | Not addressed | Explicitly not granted |
| Outside contributions | Need a CLA or contractor agreement | Easy; inbound = outbound is common | Easy; contribution terms are built into section 5 |
| Fit for a security product sold to enterprises | Keeps all commercial options; slower community adoption | Maximum adoption; no protection against a competitor shipping it | Adoption plus patent clarity, which enterprise legal teams tend to prefer |
| Can change later | Yes, owner can relicense | Released versions stay MIT forever | Released versions stay Apache forever |

Other things to weigh:

* **Repository visibility.** The GitHub repository is public, and the recovered code is on its
  branch `recovery/restore-main` since 24 Dec 2026. If the code should stay proprietary, make the
  repository private or add a proprietary notice.
* **Open core.** A common split is an Apache-2.0 agent with a proprietary control plane and
  console. That keeps adoption for the agent while protecting the commercial parts.
* **Dependencies.** Runtime dependencies (psutil: BSD-3, PyYAML: MIT, Typer: MIT) are
  compatible with all three options.
* **AI-assisted code.** Large parts of the recovered and archived code were written with
  Cursor, GitHub Copilot and Claude. Confirm with counsel how that affects ownership claims
  before choosing proprietary terms.

This is a summary for decision-making, not legal advice.
