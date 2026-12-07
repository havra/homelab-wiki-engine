# Homelab wiki engine

A small Flask app that serves a directory of markdown files as a browsable,
searchable wiki (wikilinks, tables, code highlighting, a table of contents).

This is the engine behind the private Home Lab Wiki in Ricardo Havranek's
lab. **Wiki content is not included** — only the server. Point `WIKI_PATH`
at your own markdown tree.

## Built with Grok / Grok Bot

Grok Bot and the lab's wiki-focused agents iterate on this app and on the
private pages it serves. Publishing the engine lets other people run the
same pattern without taking any of the topology or inventory those pages
describe.

## Quick start

```bash
pip install -r requirements.txt
export WIKI_PATH=/path/to/your/markdown
export WIKI_TITLE="My Wiki"
python3 wiki_app.py
```

## License

MIT. See `LICENSE`.
