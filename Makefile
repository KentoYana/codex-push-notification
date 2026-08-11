.PHONY: test check dry-run-install

test:
	python3 -m unittest discover -s tests -v

check: test
	python3 -m py_compile codex_approval_push.py install.py tests/test_codex_approval_push.py tests/test_install.py

dry-run-install:
	python3 install.py --dry-run
