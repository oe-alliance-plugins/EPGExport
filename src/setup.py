from re import search
from setuptools import setup
import setup_translate

pkg = 'Extensions.EPGExport'
with open('EPGExport/__init__.py', encoding='utf-8') as f:
    version = search(r'__version__ = "([^"]+)"', f.read()).group(1)  # The version is only kept there.

setup(name='enigma2-plugin-extensions-epgexport',
       version=version,
       description="Exports the EPG of the box as XMLTV files",
       package_dir={pkg: 'EPGExport'},
       packages=[pkg],
       package_data={pkg: ['*.png', '*.xml', 'locale/*/LC_MESSAGES/*.mo']},
       cmdclass=setup_translate.cmdclass,  # for translation
      )
