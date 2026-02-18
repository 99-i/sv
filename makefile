# change this depending on where your python site packages are.
PY_SITE ?= /usr/lib/python3.14/site-packages
DEST := $(PY_SITE)/mesonbuild

.PHONY: install
install:
	install -d "$(DEST)"
	rsync -a "mesonbuild/" "$(DEST)/"
