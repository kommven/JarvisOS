.PHONY: test iso

test:
	python3 -m pytest -q

iso:
	sudo ./build/build-iso.sh
