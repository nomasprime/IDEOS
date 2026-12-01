import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'files'))
from legacy import retire_standalone


class LegacySkillsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.agents = self.root / 'agents'
        self.claude = self.root / 'claude'
        self.skill = self.agents / 'skills/some-skill'
        self.skill.mkdir(parents=True)
        (self.skill / 'SKILL.md').write_bytes(b'original')
        (self.claude / 'skills').mkdir(parents=True)
        self.link = self.claude / 'skills/some-skill'
        self.link.symlink_to(self.skill)
        blob = hashlib.sha1(b'blob 8\0original').digest()
        tree = b'100644 SKILL.md\0' + blob
        digest = hashlib.sha1(b'tree ' + str(len(tree)).encode() + b'\0' + tree).hexdigest()
        self.lock = self.agents / '.skill-lock.json'
        self.lock.write_text(json.dumps({'version': 3, 'skills': {
            'some-skill': {'source': 'addyosmani/agent-skills', 'skillFolderHash': digest},
            'other': {'source': 'someone/other'}
        }}))
        self.archive = self.root / 'retired'

    def retire(self):
        return retire_standalone(self.agents, self.claude, self.archive, {'some-skill'})

    def test_migrates_only_recognised_unmodified_files_once(self):
        self.assertTrue(self.retire())
        self.assertFalse(self.link.is_symlink())
        self.assertFalse(self.skill.exists())
        self.assertEqual((self.archive / 'some-skill/SKILL.md').read_bytes(), b'original')
        self.assertEqual(json.loads(self.lock.read_text())['skills'], {'other': {'source': 'someone/other'}})
        self.assertFalse(self.retire())

    def test_keeps_edited_or_ambiguous_skills(self):
        (self.skill / 'SKILL.md').write_bytes(b'my edit')
        with self.assertRaisesRegex(ValueError, 'some-skill'):
            self.retire()
        self.assertTrue(self.link.is_symlink())
        self.assertTrue(self.skill.exists())
        self.assertIn('some-skill', json.loads(self.lock.read_text())['skills'])

    def test_untracked_claude_skill_and_unrelated_lock_survive(self):
        self.link.unlink()
        self.link.mkdir()
        with self.assertRaisesRegex(ValueError, 'Unmanaged Claude skill'):
            self.retire()
        self.assertTrue(self.skill.exists())
        self.assertTrue(self.link.is_dir())
        self.assertIn('other', json.loads(self.lock.read_text())['skills'])
