Adapt only the exact incompatible WeCom APK supplied in the candidate artifact.
The trusted controller checks it against the complete accepted-v2 corpus, then
stages at most one available sample for each of up to three selected historical
behavior groups using verified cache entries or the existing download path. The
grouped regression is rerun after adaptation.

When the candidate report contains `runtimeFailure`, inspect its referenced raw
captures under `work/analysis/`. Static matching succeeded, but independent
replay proved a behavior mismatch. Explain why the selected plan failed in
the running app before changing it.

Inspect the candidate's tablet and local login behavior, including caller
paths and callbacks. Follow `WeComSemanticRules.catalog` through the shared
resolver, loader binding, and strategy. Preserve the complete ordered plan
for `device_type`, `app_pad`, and `service_pad` and the accepted WeCom
behaviors. Add a distinct recognizer or strategy only when the evidence
requires it. Never select by version, APK hash, or obfuscated names.

Add focused DEX and behavior tests for correct and misleading matches.
Preserve all existing tests. Run `impad-build` without arguments and, when a
ReDroid task is attached, check the local login entry and stable QR page
on that device. Never log in or scan a QR code. Keep every selected historical
group passing the shared checker.

Do not create profiles, edit checkers/workflows, force a selected result, change
runtime acceptance, or write acceptance records. The outer controller rechecks
candidate identity, complete plan, regression, module fingerprint, and runtime
evidence. Leave changes uncommitted and summarize the observed APK behavior and
exact changed files in the task adaptation summary.
