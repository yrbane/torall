# torall — lint, tests et paquet de l'extension. Tout se lance depuis la racine.

UUID    := torall@seb
BATS    ?= $(shell command -v bats 2>/dev/null || echo ./.bats/bin/bats)
SHELLS  := src/torall-helper install.sh uninstall.sh tests/e2e.sh
BATSSRC := tests/helper.bats tests/nft-integration.bats
JS      := src/extension/extension.js src/extension/logic.js src/extension/ui/static/app.js
PY      := src/extension/ui/*.py tests/ui/*.py tests/leak-probe.py
ZIP     := dist/$(UUID).shell-extension.zip

.PHONY: all lint test e2e dist clean

all: lint test

lint:
	shellcheck $(SHELLS)
	shellcheck --shell=bats $(BATSSRC)
	shfmt -d -i 4 -ci $(SHELLS)
	for f in $(JS); do node --check $$f || exit 1; done
	python3 -B -c "import ast, sys; [ast.parse(open(f).read(), f) for f in sys.argv[1:]]" $(PY)
	node -e "JSON.parse(require('fs').readFileSync('src/extension/metadata.json','utf8'))"

test:
	$(BATS) $(BATSSRC)
	node --test tests/*.test.mjs
	python3 -B -m unittest discover -s tests/ui

# Cycle complet de l'extension dans un GNOME Shell headless isolé (local uniquement).
e2e:
	./tests/e2e.sh

dist: clean
	mkdir -p dist
	cd src/extension && zip -q -r ../../$(ZIP) . -x '*__pycache__*'
	@echo "==> $(ZIP)"

clean:
	rm -rf dist
