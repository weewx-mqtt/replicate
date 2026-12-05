#    Copyright (c) 2026 Rich Bell <bellrichm@gmail.com>
#
#    See the file LICENSE.txt for your full rights.
#

# pylint: disable=missing-module-docstring, missing-class-docstring, missing-function-docstring
# pylint: disable=invalid-name

import importlib
import unittest

import mock

import helpers

import user.weewx_common
import user.mqttreplicate

class TestApiCheck(unittest.TestCase):
    @staticmethod
    def _reload_with_api(api):
        """ Reload mqttreplicate with a stand-in weewx_common API version. """
        with mock.patch.object(user.weewx_common, 'WEEWX_COMMON_API', api):
            importlib.reload(user.mqttreplicate)

    def test_stale_weewx_common_raises_at_import(self):
        with self.assertRaises(ImportError):
            self._reload_with_api((0, 0))
        importlib.reload(user.mqttreplicate)

    def test_weewx_common_below_the_required_minor_version_raises_at_import(self):
        with self.assertRaises(ImportError):
            self._reload_with_api((1, 1))
        importlib.reload(user.mqttreplicate)

if __name__ == '__main__':
    helpers.run_tests()
