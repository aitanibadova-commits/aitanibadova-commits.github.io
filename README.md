# aitanibadova-commits.github.io

Source of [aitanibadova-commits.github.io](https://aitanibadova-commits.github.io): notes on reverse
engineering and the tools I build for it.

Posts are Markdown files in `posts/` with a small front matter block (title, date, summary,
tags). `build.py` turns them into static HTML with syntax highlighting and an Atom feed, and the
generated files are committed, so GitHub Pages serves them as they are (`.nojekyll`).

```sh
pip install markdown pygments pyyaml
python build.py            # regenerate the site
python -m http.server      # preview at http://localhost:8000
```

CI fails if the committed HTML is out of date with the sources.
