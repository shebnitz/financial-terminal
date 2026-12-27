# Tier 1 Guide: Full Field Taxonomy + Derived Metrics

This walks through what changed in the code for Tier 1, what the new
syntax means, and -- for the first time -- how to get it onto GitHub
the "real" way: a branch, a pull request, then a merge, instead of
committing straight to `main` like you did in the setup guide.

Three files changed: `sec_edgar.py` (the real changes), `app.py` (one
small fix those changes required), and `tests/test_sec_edgar.py` (new
tests covering all of it). All three are attached to this message and
have already been written into your `Financial Terminal` folder.

---

## Part 1 -- See what changed and prove it still works

### 1. Look at the diff in VS Code

Click the **Source Control** icon in the left sidebar (the branching-line
icon). You'll see `sec_edgar.py`, `app.py`, and `tests/test_sec_edgar.py`
listed as changed. Click each one -- VS Code shows old vs. new side by
side, red = removed, green = added. Skim it; don't worry about
understanding every line yet, Part 2 explains the new pieces.

### 2. Run the tests

```powershell
.venv\Scripts\python.exe -m pytest tests/ -v
```

**You'll know it worked when** you see `8 passed` (up from 3 -- five new
tests were added for the derived-metrics math).

### 3. Run the app and look at a real statement

```powershell
.venv\Scripts\python.exe -m streamlit run app.py
```

Look up `META`, pick **Income Statement**. You should now see a much
longer list of line items than before, ending in three new rows --
**Gross margin %**, **Operating margin %**, **Net margin %** -- shown
as percentages like `43.2%`, not raw dollar figures. Switch to
**Balance Sheet** and check the bottom for **Total debt**,
**LT (non-current) liabilities**, **Debt / equity**, and
**Current ratio**. Stop the app with `Ctrl+C` when you're done looking.

---

## Part 2 -- What the new syntax means

Open `sec_edgar.py` in VS Code for this part. Skip to whichever bits
you don't already recognize.

### `@dataclass` (you've seen this one -- `LineItem` used it too)

```python
@dataclass
class DerivedMetric:
    label: str
    formula: Callable[[dict[str, float | None]], float | None]
    fmt: str = "dollar"
```

`@dataclass` is a decorator (the `@` line above a class) that writes
the boring code for you: given the three fields above, it auto-generates
`__init__` so you can create one with
`DerivedMetric("Gross margin %", some_function)` and it fills in
`label`, `formula`, and defaults `fmt` to `"dollar"` since you didn't
pass one. Without `@dataclass` you'd have to hand-write that
`__init__` yourself.

### `Callable[[dict[str, float | None]], float | None]`

This is a **type hint** -- not something Python checks while running,
just documentation your editor (and you) can read. It says: `formula`
holds a function. That function takes one argument (a `dict` mapping
strings to numbers-or-`None`) and returns one number-or-`None`. In
plain terms: *a function you can call, not a plain value*.

### `float | None`

The `|` here means "or." `float | None` = "a number, or `None`."
You'll see this constantly in this file now, because SEC data is often
just... missing for a given company/period, and every formula has to
be honest about that rather than crashing or lying with a fake `0`.

### `lambda r: _safe_div(r.get("Gross profit"), r.get("Total revenue"))`

A `lambda` is a function written inline, with no `def` and no name.
`lambda r: <expression>` means "a function that takes one argument
(named `r` here) and returns `<expression>`." It's exactly equivalent
to:

```python
def compute_gross_margin(r):
    return _safe_div(r.get("Gross profit"), r.get("Total revenue"))
```

...just shorter, which is why it's used for these one-line formulas --
writing out a full `def` for each of the 8 derived metrics would be a
lot of scrolling for no extra clarity.

### `r.get("Gross profit")` instead of `r["Gross profit"]`

`.get(key)` on a dict returns `None` if the key is missing, instead of
raising a `KeyError` and crashing the program. Since a company might
not report every field every quarter, every formula uses `.get(...)`,
never `[...]`, on purpose.

### `{item.label: "dollar" for item in STATEMENTS.get(statement, [])}`

A **dict comprehension** -- a compact way to build a dictionary from a
loop. It's equivalent to:

```python
formats = {}
for item in STATEMENTS.get(statement, []):
    formats[item.label] = "dollar"
```

You've already seen the list version of this (`[item.label for item in
line_items]` was in the original code) -- a dict comprehension is the
same idea with a `key: value` pair instead of a single value.

### `f"{v:.1%}"` / `f"{v:.2f}"` / `f"{v:,.0f}"`

These are f-string **format specs** -- the part after the `:` inside
`{...}` controls how a number prints:
- `:.1%` -- as a percentage with 1 decimal place (`0.4` -> `"40.0%"`)
- `:.2f` -- as a plain decimal with 2 places (`0.5` -> `"0.50"`)
- `:,.0f` -- as a whole number with comma thousands separators
  (`449956000000` -> `"449,956,000,000"`)

---

## Part 3 -- Why `build_statement()` computes derived metrics in a
## specific order (read this before the git part)

One subtlety worth understanding, since it's a real design decision,
not just syntax: **Debt / equity** needs **Total debt**, and both are
derived metrics (neither comes straight from SEC). Look at the
`DERIVED_METRICS["Balance Sheet"]` list -- `Total debt` is listed
*before* `Debt / equity`. `build_statement()` computes every metric in
that list, top to bottom, storing each result into `row_data` as it
goes -- so by the time it's Debt/equity's turn, `row_data["Total
debt"]` already has a real number in it for every period, and the
formula can read it with `r.get("Total debt")` just like it reads any
raw SEC field. Order matters here; swapping the two would make
Debt/equity always come back `None`. `test_balance_sheet_total_debt_and_ratios`
in the test file checks exactly this.

---

## Part 4 -- Ship it properly: branch, commit, push, pull request, merge

Up to now you've committed straight onto `main`. Real projects (and
every tier from here on, per the charter's Learning Track) use a
**branch** instead: a separate line of work that doesn't touch `main`
until you're happy with it and explicitly merge it in. Here's why that
matters even working solo: it lets you look at your own whole change
as one clean diff on GitHub before it becomes permanent, and it's the
exact workflow you'd use on a team, where `main` is often protected and
nobody commits to it directly at all.

### 4. Create a branch

```powershell
git checkout -b feature/full-field-taxonomy
```

`checkout -b` means "create a new branch with this name, and switch to
it." Everything you commit from here lands on `feature/full-field-taxonomy`,
not `main`, until you merge it.

**You'll know it worked when** your terminal prompt (or VS Code's
status bar, bottom left) shows `feature/full-field-taxonomy` instead
of `main`.

### 5. Stage and commit the changes

```powershell
git add sec_edgar.py app.py tests/test_sec_edgar.py
git commit -m "Add full field taxonomy and derived metrics layer"
```

Notice this `git add` names the three files explicitly instead of
using `git add .` like the setup guide did -- naming files is a good
habit once a project has files you don't always want swept into one
commit (like `.env`, already excluded by `.gitignore`, or a
work-in-progress file you're not ready to commit).

### 6. Push the branch to GitHub

```powershell
git push -u origin feature/full-field-taxonomy
```

Unlike `main`, this branch doesn't exist on GitHub yet, so `-u origin
feature/full-field-taxonomy` both pushes it and tells git "remember
this branch's upstream is `origin`" so future `git push` calls on this
branch don't need the full name again.

**You'll know it worked when** the output includes a line with a URL
like `https://github.com/YOUR-USERNAME/financial-terminal/pull/new/feature/full-field-taxonomy`.

### 7. Open the pull request

Either click the URL from step 6, or go to your repo on GitHub -- it
usually shows a yellow banner offering to open a PR for a
recently-pushed branch. Click **Compare & pull request**. Skim the
diff GitHub shows you (same idea as VS Code's Source Control diff from
step 1, just on the web). Title's fine as-is; click **Create pull
request**.

### 8. Merge it

On the PR page, click **Merge pull request**, then **Confirm merge**.
This folds `feature/full-field-taxonomy` into `main` on GitHub.

### 9. Bring `main` back up to date locally, and clean up the branch

```powershell
git checkout main
git pull
git branch -d feature/full-field-taxonomy
```

`checkout main` switches you back; `pull` downloads the merge you just
did on GitHub into your local `main`; `branch -d` deletes the now-merged
feature branch locally (GitHub has an equivalent "Delete branch"
button on the merged PR page, if you want to clean it up there too).

**You'll know it worked when** `git status` says you're on `main` with
nothing to commit, and `sec_edgar.py` in your editor has all of
Tier 1's changes in it.

---

That's the full cycle -- branch, commit, push, PR, merge -- the same
one every remaining tier in the roadmap will reuse.
