# Run-through: `/onboard` on the recovery fixture

The fixture has one journey that works (add), one that is broken (list returns the oldest first) and one that is missing (search).

1. Copy this folder to a scratch directory outside the plugin, for example `cp -R tests/fixtures/recovery-app <scratch>/recovery-app`.
2. In the copy: `git init`, `git add .`, `git commit -m "Initial notes tool"`.
3. In a session on `claude-opus-5-5`, run `/onboard <product-id> <scratch>/recovery-app "list notes newest first"`. Use a new product id, such as `notes-fixture`.
4. Check the audit (`<folder>/inputs/audit.md`):
   - the add step is working, with evidence;
   - the list step is broken, with the failing check as evidence;
   - the search step is missing, or listed as outside the selected workflow.
5. Run `/shape <product-id> <folder>/inputs/audit.md`. Check the drafted tickets:
   - one for list;
   - one for search only if search is in the chosen workflow;
   - none for add (it is `existing` cover).
6. Check that nothing in the scratch repository changed after `/onboard` (`git status --short` is empty).

Stop after the drafts are shown if you do not want any Linear writes: nothing is published before the batch is approved.
