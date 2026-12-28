# Contributing

Thank you for your interest. The [README](README.md#getting-started) starts the app on your
computer, with invented companies to look at. [How a filing becomes a line in the graph](docs/overview.md)
goes through the app step by step and names the functions. This page has what the code does not tell you.

Everybody is treated with respect here. What that means, and whom to write to when it goes wrong, stands in
the [code of conduct](CODE_OF_CONDUCT.md).

## What is welcome

Corrections, tests, clearer documentation, a filing or a register entry that is read wrongly: send
a pull request.

With a question, or with anything bigger in mind, open an issue first and describe it in a few
sentences: a new source, a new kind of node or property, another library, a different answer of the
API. Some things that seem to be missing were left out for a reason, and it would be a pity to find
that out after you have written them.

Something wrong on one company's page can be reported in the app, without an account: "Report" in the
menu `⋮` beside the name. If the filing or the register itself has it right, our reader is at fault, and
an issue with a link to that document helps most.

A security hole is reported privately, not as an issue: [SECURITY.md](SECURITY.md).

## From a change to the merge

1. Fork the repository and make a branch from `develop`.
2. One topic for each pull request. Two fixes that do not need each other are two pull requests.
3. Run what CI runs (README, "What CI checks, before you push").
4. Open the pull request against `develop`. A draft is fine when you want to ask something on
   the way.
5. The maintainer reads it, and CI has to be green. After the merge it is on the dev site
   within minutes, and `main` follows once it has proven itself there.

## What belongs to a change

- **Tests.** A correction brings the test that would have found the error. Whatever writes to the
  graph or sends it a new statement needs one against the real database
  (`backend/tests/integration`): the stand-in the other tests use accepts any statement.
- **Documentation,** in the same pull request: the page under `docs/` that describes what you
  changed. The README only gives the overview.
- **The reason.** A comment and a commit message say why: what was wrong, how one can tell, and
  what was left as it is on purpose. Many comments end in "(findings item 123)". That is a number in the
  maintainer's own list, which is not public. The comment says what you need to know, and yours
  need no number.

## Firm rules

- **Licences.** A library or a tool comes under MIT, Apache 2.0, BSD, ISC, PSF or MPL 2.0, never
  under the GPL, AGPL, LGPL or SSPL or a commercial licence. Its licence stands beside it in
  `backend/requirements.in` or `requirements-dev.in`; the `.txt` files are generated
  ([how](docs/development.md#python-and-the-dependency-locks)).
- **No secrets** in code, tests, issues or commits. Settings come from `backend/.env`, which git
  ignores. A new one gets a line in `backend/.env.example`, empty if it is a secret, and a row in
  [`docs/configuration.md`](docs/configuration.md).
- **The data says what its source says.** No company and no stake is typed in by hand, nothing is
  guessed or smoothed, and a reader that is not sure leaves the value out.
- **People.** This is a graph of companies. Of a person it holds what a public source states about
  their part in one, and what is needed to tell two people of one name apart
  ([more](docs/lessons/scope.md#personal-data)). An issue or a pull request holds no data about a
  real person beyond the public filing it is about.
- **Test data** is made up, or cut from a public filing. Addresses in it end in `example.com` or
  `.test`, and no test asks anybody on the internet.
- **The sources are other people's servers.** The limits and pauses in `app/scraper/` stay as they
  are. Before you switch a scraper on, set `SOURCE_CONTACT` to an address of your own: the
  SEC and Wikimedia want to know who asks.

## Bigger pieces

- A new source, or a new reader in an existing one:
  [`docs/new-source-checklist.md`](docs/new-source-checklist.md), then
  [`docs/scraper-plugin-guide.md`](docs/scraper-plugin-guide.md). A new import starts as a
  command somebody runs by hand, never as a scheduled one.
- Queries: [`docs/lessons/arcadedb.md`](docs/lessons/arcadedb.md), the places where nothing fails
  and the answer is wrong, or comes only after the whole table was read.
- What went wrong before, by topic: [`docs/lessons/`](docs/lessons/).

## With a coding assistant

You are welcome to use one. [`AGENTS.md`](AGENTS.md) tells it what it needs to know. What you send is
yours: read it, run it, and be able to explain it.

## Licence

What you contribute comes under the licence of this repository, the [MIT licence](LICENSE), like
everything else in it. There is nothing to sign.
