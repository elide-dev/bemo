# Bemo source evidence

Run **Source evidence** manually on main to inspect current branch and tag
rules. A failing result identifies missing controls. No release job depends
on this workflow yet.

Review the JSON proposals in this directory before applying any rule.
Preserve existing checks and stricter controls. Compare against live rules
and audit bypass permissions. Confirm that consumers do not depend on moving
tags before protecting all tags. Committing these files changes no settings.

Assign maintainers to review release code and add CODEOWNERS before enabling the review rule. Account for Cargo, FFI and JVM inputs and verify the draft asset set before publication.

Once rules, the enforcement start date, the public source policy and the issuer
have been reviewed, set the repository variable `SLSA_SOURCE_ISSUANCE` to
`true` to begin signing new main commits. The issuer writes Git notes.
Run the manual workflow with `verify` enabled to require both signed records
for that exact revision. Only enforce this in releases after qualification.
Do not backdate evidence. Build isolation and reproducibility require separate
verification.
