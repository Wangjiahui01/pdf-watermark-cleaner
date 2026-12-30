# Third-party notices

This application bundles or uses the following third-party software. Their respective licenses continue to apply.

| Component | Version used for this release | License | Upstream |
|---|---:|---|---|
| PyMuPDF / MuPDF | 2.1 | GNU AGPL-3.0 or Artifex Commercial License | [PyMuPDF](https://github.com/pymupdf/PyMuPDF) |
| Pillow | 10.1.0 | HPND | [Pillow](https://github.com/python-pillow/Pillow) |
| tkinterdnd2 | 0.7.0 | MIT | [tkinterdnd2](https://github.com/Eliav2/tkinterdnd2) |
| tkDnD bundled in tkinterdnd2 | 2.10.3 | Tcl/Tk license terms | [tkDnD](https://github.com/petasis/tkdnd) |
| PyInstaller | 6.1.0 | GPL-2.0-or-later with the PyInstaller bootloader exception | [PyInstaller](https://github.com/pyinstaller/pyinstaller) |
| MCP Python SDK | 2.4.0 | MIT | [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) |
| lxml | 6.1.0 | BSD-3-Clause | [lxml](https://github.com/lxml/lxml) |
| charset-normalizer | 3.4.7 | MIT | [charset-normalizer](https://github.com/jawah/charset_normalizer) |
| fontTools | 4.63.0 | MIT | [fontTools](https://github.com/fonttools/fonttools) |
| MarkupSafe | 3.0.3 | BSD-3-Clause | [MarkupSafe](https://github.com/pallets/markupsafe) |
| pyreadline3 | 3.5.4 | BSD | [pyreadline3](https://github.com/pyreadline3/pyreadline3) |
| setuptools | 65.5.0 | MIT | [setuptools](https://github.com/pypa/setuptools) |
| Python | 3.11 | Python Software Foundation License | [Python](https://www.python.org/downloads/source/) |
| Tcl/Tk | bundled with Python | Tcl/Tk license terms | Included under `_internal\tk\license.terms` in the Windows package |

PyMuPDF is distributed in this project under the AGPL-3.0 path. The complete AGPL text is in [`LICENSE`](LICENSE). PyInstaller's bootloader exception permits distribution of applications built with PyInstaller under other terms, subject to the exception and its license. The release archive keeps the runtime's upstream notice files where supplied by the bundled packages.

The `licenses/third-party/` folder contains the license texts collected for the Windows build, including `MCP-SDK-LICENSE`. The release package also keeps runtime-provided notice files under `_internal` where available.

Bundled license text mapping: Pillow is `licenses/third-party/Pillow-LICENSE`; tkinterdnd2 is `licenses/third-party/tkinterdnd2-LICENSE.txt` (the tkDnD extension it wraps follows Tcl/Tk license terms, with Tcl/Tk terms in `Tcl-Tk-license.terms`); PyInstaller is `licenses/third-party/PyInstaller-COPYING.txt`; lxml is `lxml-LICENSE.txt` and `lxml-LICENSES.txt`; charset-normalizer is `charset-normalizer-LICENSE`; fontTools is `fontTools-LICENSE` and `fontTools-LICENSE.external`; MarkupSafe is `MarkupSafe-LICENSE.txt`; pyreadline3 is `pyreadline3-LICENSE.md`; setuptools is `setuptools-LICENSE`; Python is `Python-LICENSE.txt`; Tcl/Tk is `Tcl-Tk-license.terms`.
