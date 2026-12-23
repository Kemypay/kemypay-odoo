"""Structure of the Odoo module and of the public repository (no Odoo needed)."""
import ast
import hashlib
import re
import unittest
import xml.etree.ElementTree as ET

from tests._load import MODULE, ROOT, load_api

FORBIDDEN = {'7f9f0fee24a32d38', '32c002a10b29b0e3', 'e0cdb825437213f3', '6fc5dc837b912078', '697e7458abc07661',
             'e112c4b7454aa135', '95a5bde3268419e6', 'cb4043b2b7f31179', '7584adda721543c1'}
REGIONAL = {'3f5053b3ae70794b', '6f0831d7a692ac8d', 'fb667a38e1128727', 'ec27fc4a6f37992f'}
TEXT = {'.py', '.xml', '.md', '.po', '.pot', '.csv', '.html', '.txt', '.cfg', '.toml', '.yml', ''}


def fingerprint(word):
    return hashlib.sha256(word.encode()).hexdigest()[:16]


def published_files():
    for path in ROOT.rglob('*'):
        parts = set(path.relative_to(ROOT).parts)
        if parts & {'.git', '__pycache__', '.venv', 'venv'} or path.name == 'OPEN_QUESTIONS.md' or not path.is_file():
            continue
        if path.suffix in TEXT:
            yield path


class ModuleTest(unittest.TestCase):

    def manifest(self):
        return ast.literal_eval((MODULE / '__manifest__.py').read_text())

    def test_manifest_and_data_files(self):
        manifest = self.manifest()
        self.assertEqual(manifest['depends'], ['payment'])
        self.assertEqual(manifest['author'], 'KemyPay Team')
        self.assertEqual(manifest['version'], load_api().VERSION)
        for name in manifest['data']:
            self.assertTrue((MODULE / name).is_file(), name)
        for name in manifest['images']:
            self.assertTrue((MODULE / name).is_file(), name)

    def test_xml_is_well_formed_and_images_exist(self):
        for path in MODULE.rglob('*.xml'):
            tree = ET.parse(path)
            for field in tree.iter('field'):
                if field.get('file'):
                    self.assertTrue((ROOT / field.get('file')).is_file(), field.get('file'))

    def test_python_compiles(self):
        for path in MODULE.rglob('*.py'):
            compile(path.read_text(), str(path), 'exec')

    def test_translations_cover_the_template(self):
        pot = (MODULE / 'i18n' / 'payment_kemypay.pot').read_text()
        fr = (MODULE / 'i18n' / 'fr.po').read_text()
        ids = set(re.findall(r'^msgid "(.+)"$', pot, re.M))
        self.assertTrue(ids)
        self.assertEqual(ids, set(re.findall(r'^msgid "(.+)"$', fr, re.M)))

    def test_version_in_changelog(self):
        self.assertIn('## %s — ' % load_api().VERSION, (ROOT / 'CHANGELOG.md').read_text())


class PublicRepositoryTest(unittest.TestCase):

    def test_no_provider_name_no_regional_positioning_one_email(self):
        for path in published_files():
            text = path.read_text(errors='ignore')
            words = re.findall(r'[a-z0-9]+(?:\.[a-z0-9]+)*', text.lower())
            self.assertEqual([w for w in words if fingerprint(w) in FORBIDDEN], [], str(path))
            self.assertEqual([w for w in words if fingerprint(w) in REGIONAL], [], str(path))
            for email in re.findall(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}', text):
                if not (email.endswith('@example.com') or email.endswith('.example')):
                    self.assertEqual(email, 'hi@kemypay.com', '%s: %s' % (path, email))
            self.assertIsNone(re.search(r'sk_(test|live)_(?!fake_)[A-Za-z0-9]{6,}', text), str(path))

    def test_open_questions_stay_private(self):
        self.assertIn('OPEN_QUESTIONS.md', (ROOT / '.git' / 'info' / 'exclude').read_text())
        self.assertIn('OPEN_QUESTIONS.md export-ignore', (ROOT / '.gitattributes').read_text())


if __name__ == '__main__':
    unittest.main()
