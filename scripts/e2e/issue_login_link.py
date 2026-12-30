"""Issue a local test login through an explicitly configured application provider.

Executed by login-link.sh inside the application's Django shell. The provider
owns its account/token schema; the Factory never assumes a business data model.
"""
import importlib
import os
from pathlib import Path
from urllib.parse import urlsplit
from django.db import connection

if not str(connection.settings_dict['NAME']).startswith(('sample_dev_', 'tr_dev_')):
    raise RuntimeError('NG: login links are restricted to sample_dev_* or tr_dev_* databases')
target = os.environ.get('FACTORY_E2E_LOGIN_PROVIDER', '')
if ':' not in target:
    raise RuntimeError('NG: configure FACTORY_E2E_LOGIN_PROVIDER=module:function')
module, name = target.rsplit(':', 1)
account = os.environ['SAMPLE_E2E_CL']
create = os.environ.get('SAMPLE_E2E_CREATE_CL') == '1'
if create and not account.startswith('E2E-'):
    raise RuntimeError('NG: only E2E- test accounts may be created')
base = os.environ['SAMPLE_E2E_FE_URL'].rstrip('/')
origin = urlsplit(base)
if origin.scheme != 'http' or origin.hostname not in ('localhost', '127.0.0.1', '::1'):
    raise RuntimeError('NG: expected a local HTTP frontend URL')
provider = getattr(importlib.import_module(module), name)
url = provider(account=account, frontend_url=base, create_test_account=create,
               expires_seconds=3600, revoke_previous=True)
parsed = urlsplit(url)
if (parsed.scheme, parsed.netloc) != (origin.scheme, origin.netloc):
    raise RuntimeError('NG: provider returned a different frontend origin')
out = Path(os.environ['SAMPLE_E2E_OUT'])
fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(fd, 'w', encoding='utf-8') as stream:
    os.chmod(out, 0o600)
    stream.write(url + '\n')
print('ISSUED')
