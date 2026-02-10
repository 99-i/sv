PY_SITE ?= /usr/lib/python3.14/site-packages

all:
	install -d $(PY_SITE)/mesonbuild/modules
	install -d $(PY_SITE)/mesonbuild/sv
	install -m 0644 mesonbuild/modules/sv.py $(PY_SITE)/mesonbuild/modules/sv.py
	install -m 0644 mesonbuild/sv/__init__.py $(PY_SITE)/mesonbuild/sv/__init__.py
	install -m 0644 mesonbuild/sv/dependency.py $(PY_SITE)/mesonbuild/sv/dependency.py
	install -m 0644 mesonbuild/sv/module.py $(PY_SITE)/mesonbuild/sv/module.py
