PYTHON ?= python3

.PHONY: run test smoke install uninstall memory

run:
	./run.sh

test:
	PYTHONPATH=src $(PYTHON) -m unittest discover -s tests -v

smoke:
	PYTHONPATH=src $(PYTHON) tools/ui_smoke.py
	PYTHONPATH=src $(PYTHON) tools/native_dialogs_smoke.py
	PYTHONPATH=src $(PYTHON) tools/background_host_smoke.py
	PYTHONPATH=src $(PYTHON) tools/setup_smoke.py
	PYTHONPATH=src $(PYTHON) tools/background_dialog_smoke.py
	PYTHONPATH=src $(PYTHON) tools/notification_smoke.py
	PYTHONPATH=src $(PYTHON) tools/tray_smoke.py

install:
	./install.sh

uninstall:
	./uninstall.sh

memory:
	$(PYTHON) tools/measure_memory.py --runs 2 --json docs/memory-results.json
