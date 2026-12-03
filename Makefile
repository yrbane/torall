# torall — lint, tests et paquet de l'extension. Tout se lance depuis la racine.

UUID    := torall@seb
BATS    ?= $(shell command -v bats 2>/dev/null || echo ./.bats/bin/bats)
SHELLS  := src/torall-helper install.sh uninstall.sh tests/e2e.sh
BATSSRC := tests/helper.bats tests/nft-integration.bats
JS      := src/extension/extension.js src/extension/logic.js
ZIP     := dist/$(UUID).shell-extension.zip

.PHONY: all lint test e2e dist clean

all: lint test

lint:
	shellcheck $(SHELLS)
	shellcheck --shell=bats $(BATSSRC)
	shfmt -d -i 4 -ci $(SHELLS)
	for f in $(JS); do node --check $$f || exit 1; done
	node -e "JSON.parse(require('fs').readFileSync('src/extension/metadata.json','utf8'))"

test:
	$(BATS) $(BATSSRC)
	node --test tests/*.test.mjs

# Cycle complet de l'extension dans un GNOME Shell headless isolé (local uniquement).
e2e:
	./tests/e2e.sh

dist: clean
	mkdir -p dist
	cd src/extension && zip -q -r ../../$(ZIP) .
	@echo "==> $(ZIP)"

clean:
	rm -rf dist
