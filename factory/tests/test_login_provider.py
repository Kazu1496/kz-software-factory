"""Public login adapter contract, using a fictional application provider."""
import contextlib
import io
import os
from pathlib import Path
import runpy
import tempfile
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT=Path(__file__).resolve().parents[2]

class LoginProviderTest(unittest.TestCase):
    def invoke(self, env, database='sample_dev_demo'):
        django=ModuleType('django');db=ModuleType('django.db')
        db.connection=SimpleNamespace(settings_dict={'NAME':database})
        provider=ModuleType('fictional_test_provider')
        provider.issue=Mock(return_value='http://localhost:8080/login?token=fictional-token')
        output=io.StringIO()
        with patch.dict('sys.modules',{'django':django,'django.db':db,'fictional_test_provider':provider}), \
             patch.dict(os.environ,env,clear=True),contextlib.redirect_stdout(output):
            runpy.run_path(str(ROOT/'scripts/e2e/issue_login_link.py'))
        return output.getvalue(),provider.issue

    def test_url_is_private_file_and_provider_gets_lifetime_contract(self):
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp)/'login.txt'
            env={'FACTORY_E2E_LOGIN_PROVIDER':'fictional_test_provider:issue',
                 'SAMPLE_E2E_CL':'E2E-demo','SAMPLE_E2E_FE_URL':'http://localhost:8080',
                 'SAMPLE_E2E_CREATE_CL':'1','SAMPLE_E2E_OUT':str(out)}
            stdout,issue=self.invoke(env)
            self.assertEqual(stdout,'ISSUED\n')
            self.assertIn('fictional-token',out.read_text())
            if os.name!='nt':self.assertEqual(out.stat().st_mode & 0o777,0o600)
            issue.assert_called_once_with(account='E2E-demo',frontend_url='http://localhost:8080',
                                          create_test_account=True,expires_seconds=3600,revoke_previous=True)

    def test_secondary_development_database_uses_the_same_provider(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {'FACTORY_E2E_LOGIN_PROVIDER': 'fictional_test_provider:issue',
                   'SAMPLE_E2E_CL': 'E2E-demo', 'SAMPLE_E2E_FE_URL': 'http://localhost:8080',
                   'SAMPLE_E2E_OUT': str(Path(tmp) / 'login.txt')}
            stdout, issue = self.invoke(env, database='tr_dev_demo')
            self.assertEqual(stdout, 'ISSUED\n')
            issue.assert_called_once()

    def test_nonlocal_database_is_rejected_before_provider(self):
        with self.assertRaisesRegex(RuntimeError,'restricted'):
            self.invoke({},database='production')

    def test_missing_provider_is_explicit(self):
        with self.assertRaisesRegex(RuntimeError,'configure'):
            self.invoke({})

    def test_real_account_creation_is_rejected(self):
        with self.assertRaisesRegex(RuntimeError,'E2E-'):
            self.invoke({'FACTORY_E2E_LOGIN_PROVIDER':'fictional_test_provider:issue',
                         'SAMPLE_E2E_CL':'real-account','SAMPLE_E2E_CREATE_CL':'1'})

    def test_nonlocal_frontend_is_rejected(self):
        with self.assertRaisesRegex(RuntimeError,'local HTTP'):
            self.invoke({'FACTORY_E2E_LOGIN_PROVIDER':'fictional_test_provider:issue',
                         'SAMPLE_E2E_CL':'E2E-demo','SAMPLE_E2E_FE_URL':'https://example.com'})
