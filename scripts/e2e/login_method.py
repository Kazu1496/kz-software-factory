"""Change a local test account's login method through an application provider.

Use only for an authorized account-setting change; restore the previous method
after testing. Application model details stay in the consuming repository.
"""
import importlib
import os
from django.db import connection

if not str(connection.settings_dict['NAME']).startswith('sample_dev_'):
    raise RuntimeError('NG: account changes are restricted to sample_dev_* databases')
method = os.environ['SAMPLE_E2E_LOGIN_METHOD']
if method not in ('password', 'login_link'):
    raise RuntimeError('NG: unsupported login method')
target = os.environ.get('FACTORY_E2E_METHOD_PROVIDER', '')
if ':' not in target:
    raise RuntimeError('NG: configure FACTORY_E2E_METHOD_PROVIDER=module:function')
module, name = target.rsplit(':', 1)
before = getattr(importlib.import_module(module), name)(
    account=os.environ['SAMPLE_E2E_CL'], method=method)
print('LOGIN_METHOD', before, '->', method)
