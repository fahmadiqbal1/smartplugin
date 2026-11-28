# Product link: create or attach, publish, reconcile, update

Reference for `/shape` (and later `/onboard`). It is not a skill. It says how to tie a product to its repository and Linear project, and how to write tickets there without duplicates or unapproved writes. `portfolio.py <command>` means `python3 "<plugin root>/scripts/portfolio.py" <command>` (or `python` or `py -3`). The lock holder is this session: `portfolio.py` reads its id from `CLAUDE_CODE_SESSION_ID`, so `--holder` is not passed. Files the script reads back (listings, remote text, proposals) go in `<folder>/reads/`, where `<folder>` is the first line of `portfolio.py status <product>`; the script refuses files outside the product folder. Every Linear and GitHub write is recorded in the journal (`portfolio.py journal <product>`) before and after it happens.

Placeholders: `<product>` is the product id, `<M>` a milestone id, `<T>` a draft id, `<owner>/<name>` the repository.

## Create or attach
The order is fixed.

1. **Attach what exists.** Read the product repository's remote (`git -C <repo> remote get-url origin`) and the Linear project (`list_projects` by name, then `get_project`). Show the lead what was found. On the lead's yes, remember each as `attached`. Do not attach by guess: a match must be the object the lead names.
2. **Anything to create.** Record the intent: `portfolio.py intent <product> --linear-team <team> [--project-name <name>] [--repo-owner <owner> --repo-name <name> --visibility private|public]`. Show it to the lead: owner or account, Linear team, repository name and visibility, project name. On the lead's yes: `portfolio.py approve-intent <product> --approved-by <lead>`. Then `portfolio.py plan-creation <product>` and `portfolio.py lock <product>`. For each planned entry (repository, then project): `portfolio.py begin <product> <key>` (it prints the marker), the create, then `portfolio.py done <product> <key> --remote-id <id>`.
3. **Repository.** `gh repo create <owner>/<name> --private --description "<one-line purpose> pipeline-id: <product>/repo"`. The remote id recorded is `https://github.com/<owner>/<name>`. Public visibility only when the approved intent says `public`; then drop `--private` and use `--public`.
4. **Linear project.** `save_project` with `name`, `addTeams: [<team>]` and a `description` containing the line `pipeline-id: <product>/project`. The remote id is the project id the tool returns.
5. **Read back and record.** Read both back (`gh repo view <owner>/<name> --json nameWithOwner,description,url`; `get_project`). For an object recorded as `created`, confirm the line `pipeline-id: <product>/repo` (repository) or `pipeline-id: <product>/project` (project) is in its description. For an object recorded as `attached`, confirm it is the one the lead named in step 1: the repository's `nameWithOwner` and `url`, and the project's id and its team; it carries no marker and none is added (that would be a write the journal does not cover). A destination may mix the two. `list_teams` gives the team id. Record `portfolio.py destination <product> --repo-remote <url> --linear-team-id <id> --project-id <id> --repo-how created|attached --project-how created|attached` with the verified values. Then `portfolio.py unlock <product>`.

If a create returns an error saying nothing was created, or its outcome is unknown, handle it as in "Publishing a batch", step 5.

## Replacing a destination
A different repository, Linear team or project is recorded only with `portfolio.py destination <product> … --replace --approved-by <lead>`, after the lead's yes. Resolve every pending or unknown entry first.
- Team or project changed, with tickets published: `--published keep` when the lead moved the issues to the new project (same team); read the new project's issues as in "Reconciling an unknown entry" into `<folder>/reads/` and pass `--published-listing <file>`. Otherwise `--published replan`: the batch is published again in the new project, and the old records stay in the destination history.
- Repository changed, with progress recorded: `--progress keep` only when the new remote holds the same history (renamed or transferred); otherwise `--progress reset` and run `/accept-milestone` again.

Then approve the batch again.

## Standing-scope publication

The source-intake controller uses the existing issue journal and canonical batch dependencies under explicit owner-approved `Feature intake` scope. Native relation creation can replace concurrent human edits, so the autonomous path does not call it; interactive linking remains separate below. It allocates a native UUID before each create and reads the complete destination back; pending writes are reconciled, never blindly repeated. Existing features are attached by verified identity or stable marker, never title alone. Standing brief and batch provenance is labelled `kind=standing`. No runtime source pack is published. Interactive publication below retains its manual approval flow.

## Publishing a batch
1. `portfolio.py approval-status <product> --milestone <M>` must print `APPROVAL MATCHES`. Then `portfolio.py lock <product>` and `portfolio.py publish-plan <product> --milestone <M>`.
2. For each entry in the printed order: `portfolio.py check-destination <product> --repo-remote <url> --linear-team-id <id> --project-id <id>` with the exact values the call will use; then `portfolio.py begin <product> <key>`; then the write; then `portfolio.py done`.
3. **Issue.** `save_issue` with `team`, `project`, `title` from `batch.json`, and `description` equal to the draft file's content exactly. No `milestone`, `labels`, `cycle` or `assignee`: each would be an extra write the journal does not cover. Then `portfolio.py done <product> <key> --remote-id <issue key> --written-file <draft file>`. Re-read the ticket with `get_issue` and confirm the description matches the draft (team rule 7 in `linear-ticket`). Linear returns the `+++ Agent notes` collapsible as `>>>`; that is the only difference allowed. Any other difference: stop and show the lead. Save the re-read description to `<folder>/reads/<T>-created.md` and record it with `portfolio.py written <product> <key> --file <that file>`, so later updates compare against the text Linear holds.
4. **Link.** `save_issue` with `id: <issue key>` and `blockedBy: [<blocking issue key>]`. Then `portfolio.py done <product> <key> --remote-id <issue key>-blocked-by-<blocking key>`.
5. **Errors.** A write that returns an error saying nothing was created: `portfolio.py failed <product> <key> --reason "<text>" --class transient|prerequisite|defect`. A write that times out, or whose response is lost or unclear: `portfolio.py unknown <product> <key> --reason "<text>"`; stop that entry and everything that depends on it. Continue with independent entries only.
6. `portfolio.py unlock <product>` when done, and report the journal (`portfolio.py journal <product>`).

## Reconciling an unknown entry
Read the whole destination, every page: `list_issues` with `project` and `fields: [id, title, description]`, following `cursor` while `hasNextPage`; `list_projects` for a project; `gh repo view` for a repository; `get_issue` with `includeRelations: true` for a link. Write what was read to a JSON file in `<folder>/reads/`: for a repository, project or issue, a list of `{"id", "title", "body"}` (an issue's id is its key, its body is its description; a repository's id is its URL, its body its description); for a link, a list of `{"from", "to"}` relations read from the issue (remote ids). Run `portfolio.py reconcile <product> <key> --candidates <file>`.
- `FOUND`: the entry is done.
- `UNRESOLVED`: the entry stays unknown. Show the lead any title-only candidates; never attach them.

An empty listing is not proof the create failed: a create can complete late or be invisible to a fresh read. The only ways out of unknown are a later `FOUND`, the lead's own finding (`portfolio.py resolve <product> <key> --by <lead> --found <id>|--absent --note "<text>"`), or a safe-repeat mechanism recorded with `portfolio.py verify-mechanism` and used with `portfolio.py safe-repeat`. None is recorded until the connector run verifies one.

## Updating a published ticket
1. Read the description with `get_issue`, and the comments with `list_comments`. Save the description to `<folder>/reads/<T>-base.md`; its sha256 (`shasum -a 256`, or `sha256sum`) is the base.
2. Build the new text from that file with insertions only (team rules 2 to 7 in `linear-ticket`).
3. Immediately before the check, read the description again into `<folder>/reads/<T>-now.md`. Then `portfolio.py update-check <product> <key> --remote-file <folder>/reads/<T>-now.md --base-sha <sha256 of the base file> --proposed-file <new text, also in reads/>`; a ticket edited in between is refused. `HUMAN EDITS PRESENT`, or any refusal: stop, show the lead both versions, write nothing.
4. On `UPDATE OK` and the lead's yes: `save_issue` with `id` and `patch` operations (insertions only), then re-read with `get_issue`, confirm every earlier line is intact, and record the new text with `portfolio.py written <product> <key> --file <re-read text>`.

## Never
- A create while another holder has the lock.
- A create without its approval recorded.
- A second create after an unknown outcome, except by the three ways out above.
- Adopting an object because its title matches.
- Linear milestones, labels or project updates in the pilot: each would be a write the journal does not cover.
