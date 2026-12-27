# Tier 2 Guide: Field Toggle & Preset System

This walks through what changed for Tier 2 (the checklist from Section
7 of the charter): a `Preset` data structure and 5 presets, grouped
checkboxes replacing the old flat multiselect, and a preset selectbox
wired up with state that survives switching statements. Along the way
we hit a genuine Streamlit gotcha worth understanding, not just working
around -- Part 2 covers it.

Four files changed: `sec_edgar.py` (categories + presets), `app.py`
(the whole sidebar), and both test files, `tests/test_sec_edgar.py`
(preset/category logic) and a new `tests/test_app.py` (the UI itself,
driven headlessly). All four are attached to this message and have
already been written into your `Financial Terminal` folder.

---

## Part 1 -- See what changed and prove it still works

### 1. Look at the diff in VS Code

Source Control panel, same as before. `app.py`'s diff is the biggest
one this time -- the sidebar went from four widgets to a preset
selectbox plus a couple dozen grouped checkboxes.

### 2. Run the tests

```powershell
.venv\Scripts\python.exe -m pytest tests/ -v
```

**You'll know it worked when** you see `23 passed` (up from 11 -- 5 new
tests for the preset/category logic in `sec_edgar.py`, plus 7 brand new
ones in `tests/test_app.py` that actually click buttons and toggle
checkboxes in a headless copy of the app itself -- more on that below).

### 3. Run the app and try the presets

```powershell
.venv\Scripts\python.exe -m streamlit run app.py
```

Look up META, Balance Sheet. The sidebar now has a **Preset** dropdown
(starts on "Full") above a long list of checkboxes grouped under
**Assets**, **Liabilities**, **Equity**, and **Leverage & liquidity**
subheadings. Switch the preset to **Concise** -- most boxes uncheck,
leaving just the handful of fields that preset defines. Manually check
one more box (try **Goodwill**), then switch the **Statement** dropdown
to Income Statement and back to Balance Sheet -- Goodwill should still
be checked. Click **Fetch data** and confirm the table only shows the
checked rows. Stop the app with `Ctrl+C` when you're done.

---

## Part 2 -- What the new syntax means, and a real gotcha

Open `app.py` in VS Code for this part.

### The `Preset` dataclass (in `sec_edgar.py`)

```python
@dataclass
class Preset:
    label: str
    fields: set[str]
```

Same `@dataclass` shortcut you've seen twice now (`LineItem`,
`DerivedMetric`). The new piece is `set[str]` -- a **set**, not a
`list`. A set holds unique values with no order and no duplicates, and
supports `&` (intersection) and `-` (difference) directly, which is
exactly what `preset_default_fields()` uses:

```python
return preset.fields & all_fields
```

`&` here means "everything in both sets" -- a preset's full field list
(which can span all three statements) intersected with just the fields
*this one* statement actually has. If `preset.fields` were a `list`
instead, you'd need a slower, clunkier loop to do the same thing.

### `st.session_state` callbacks (`on_change`)

```python
st.selectbox("Preset", PRESET_LABELS, key="preset_choice", on_change=_apply_preset)
```

`on_change` names a function to run the instant the widget's value
changes -- *before* Streamlit reruns your script from the top. That
timing is the whole trick: `_apply_preset()` writes new values into
`st.session_state` for every checkbox, and because it does that before
the checkboxes get redrawn, they pick up the new values immediately.
Do the same `st.session_state[key] = ...` assignment *after* a widget
with that key has already been drawn in the same run, and Streamlit
raises an error -- a callback is the sanctioned way around that.

### The gotcha: Streamlit forgets widgets that don't get drawn

Here's something that actually broke during this build, worth knowing
about rather than hiding: the first version of this code stored each
checkbox's on/off state *only* in that checkbox's own
`st.session_state[key]`. It worked fine right up until you switched
from Balance Sheet to Income Statement and back -- at which point a
manual toggle you'd made on the Balance Sheet had silently reverted.

The reason: Streamlit only keeps a widget's state in `session_state`
for as long as that widget keeps getting drawn on every rerun. The
moment a run doesn't instantiate a given `key` (because you're now
looking at Income Statement, so Balance Sheet's checkboxes just don't
get created that run), Streamlit quietly drops that key. It's not a
bug in Streamlit -- it's intentional cleanup, so switching statements
back and forth doesn't spend just its own memory. But it means a widget
key is not safe as your *only* copy of something you need to remember
long-term.

The fix is `st.session_state.field_toggles`, a plain nested dictionary
-- `{statement: {label: bool}}` -- that isn't tied to any widget at
all, so Streamlit never touches it:

```python
checked = st.checkbox(label, key=key)
stmt_toggles[label] = checked  # copy the live value into the durable dict
```

Every checkbox copies its current value into `field_toggles`
immediately after being drawn. When you come back to a statement later
and its checkbox widgets get recreated from scratch, they read their
starting value from `field_toggles` (not from the widget key, which
may have been forgotten) rather than from a preset default. This is a
pattern worth remembering for any Streamlit app: **if you need to
remember something across a widget disappearing and reappearing, keep
it in your own plain dictionary, not just in that widget's key.**

### `dict.setdefault(key, {})`

```python
stmt_toggles = st.session_state.field_toggles.setdefault(statement, {})
```

`setdefault(key, default)` means "give me `dict[key]`, and if it's not
there yet, create it as `default` first." One line instead of:

```python
if statement not in st.session_state.field_toggles:
    st.session_state.field_toggles[statement] = {}
stmt_toggles = st.session_state.field_toggles[statement]
```

### `statement_categories()` grouping fields for the sidebar

```python
def statement_categories(statement: str) -> dict[str, list[str]]:
    groups: dict[str, list[str]] = {}
    for item in STATEMENTS.get(statement, []):
        groups.setdefault(item.category, []).append(item.label)
    ...
    return groups
```

Builds `{"Assets": ["Cash and cash equivalents", ...], "Liabilities":
[...], ...}` by walking every field once and dropping its label into
its category's list (creating that list the first time, via
`setdefault` again). `app.py`'s sidebar loop just does
`for category, labels in statement_categories(statement).items():` and
draws one subheading per category -- the grouping logic lives entirely
in `sec_edgar.py`, and `app.py` doesn't know or care how the categories
were decided.

### Testing an actual Streamlit UI: `AppTest`

`tests/test_app.py` is new, and it's not testing `sec_edgar.py` this
time -- it's testing `app.py` itself, the real sidebar, checkboxes, and
buttons, using Streamlit's built-in `AppTest`:

```python
at = AppTest.from_file(APP_PATH).run()
at.selectbox(key="preset_choice").select("Concise").run()
checked = {cb.label: cb.value for cb in at.sidebar.checkbox}
assert checked["Total assets"] is True
```

`AppTest` actually runs `app.py` top to bottom in a hidden, headless
copy of Streamlit -- clicking `.select(...)` or `.check()` on a widget
and then `.run()` simulates exactly what happens in a browser when you
click something, minus the browser. This is how the statement-switch
bug above got caught: a test that clicks through "select Concise, check
Goodwill, switch to Income Statement, switch back to Balance Sheet,
assert Goodwill is still checked" failed the first time it was written,
which is what led to the `field_toggles` fix.

---

## Part 3 -- Ship it: branch, commit, push, pull request, merge

Same cycle as Tier 1, new branch name.

### 4. Create a branch

```powershell
git checkout -b feature/field-toggles-presets
```

### 5. Stage and commit

```powershell
git add sec_edgar.py app.py tests/test_sec_edgar.py tests/test_app.py
git commit -m "Add field toggle/preset system (Tier 2)"
```

### 6. Push, open the PR, merge, sync `main`

```powershell
git push -u origin feature/field-toggles-presets
```

Click the URL the output gives you (or the yellow banner on GitHub),
**Compare & pull request**, skim the diff, **Create pull request**,
then **Merge pull request** -> **Confirm merge**. Back in VS Code:

```powershell
git checkout main
git pull
git branch -d feature/field-toggles-presets
```

**You'll know it worked when** `git status` says you're on `main` with
nothing to commit, and the sidebar in `app.py` has all of Tier 2's
changes in it.

---

That's Tier 2. Per the charter, Tier 3 (the peer comparison panel) is
next once you've been through this cycle.
