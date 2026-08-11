.PHONY: test check dry-run-install

test:
	python3 -m unittest discover -s tests -v

check: test
	python3 -m py_compile codex_notify.py tests/test_codex_notify.py
	git diff --check

dry-run-install:
	python3 codex_notify.py install --dry-run --executable /opt/homebrew/bin/codex-notify
