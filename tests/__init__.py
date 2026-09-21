# -*- coding: UTF-8 -*-
# API Router add-on for NVDA
# Copyright (C) 2026 Oriol Gomez
# This file is covered by the GNU General Public License.
# See the file COPYING.txt for more details.

"""Unit tests for the API Router add-on.

They run with a plain Python interpreter, outside NVDA:
``uv run python -m unittest discover -s tests``.
test_routing covers the NVDA-independent routing rules. test_controllerHooks
swaps the real function pointers of the installed NVDA's nvdaHelperLocal.dll,
with NVDA's Python modules stubbed out, and is skipped when that DLL is not found.
"""
