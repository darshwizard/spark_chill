# Contributing

spark_chill touches kernel drivers, firmware behavior and Secure Boot keys. People and AI
agents need to be able to follow what it does and why without reading every line. So
**readability is a feature here**, and we treat it as one.

## Writing docs

- **Lead with the answer.** The first sentence of a page or section says what it is for.
- **Plain words first, details second.** For example: "the fans only reach full speed at
  101 °C", then the step table, then the firmware detail.
- **One topic per page.** The README stays short and links to `docs/` pages.
- **Show the command, then say what it does.** Mark anything that changes the machine.
- **Say what was measured, and how.** Give the date, the conditions and where the raw data
  lives. Keep measurements separate from other people's reports, and link sources.
- **Charts:** give every chart alt text that states its takeaway, light and dark versions,
  and the data in `results/`. Generate them with `tools/make_charts.py`.

## Writing code

- Name things for what they mean (`hottest_c`, `release_c`), not how they're computed.
- Put the "why" in a comment, especially for safety behavior.
- Prefer small, plain functions with tests over clever ones.
- Keep safety rules visible. Every place that touches fans, clocks or keys should make
  clear what happens when something fails.

## Changelog and commit messages

Every change gets a [CHANGELOG.md](CHANGELOG.md) entry under one of: **Added, Changed,
Fixed, Removed, Improved readability**.

- Use **Improved readability** when the point of the change is to make docs or code
  easier to understand, with no change in behavior. Say what was made clearer.
- Write commit subjects the same way: neutral, specific and in the imperative. For
  example: "Improve README readability: plain-language overview and linked docs pages".

## Before you push

```sh
(cd controller && python3 -m unittest)
(cd throttle && python3 -m unittest)
bash -n install.sh uninstall.sh make-signing-key.sh
```

Never commit private keys, machine serial numbers or UUIDs, or personal details.
