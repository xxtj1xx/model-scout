from pathlib import Path
import subprocess
from unittest.mock import patch

import projects
import project_files
import test_v4


class ProjectTests(test_v4.Isolated):
    def setUp(self):
        super().setUp()
        self.root=self.home/"project"
        self.a=self.write(self.root/"old/main.py",b"def compute_token():\n    return 'amber'\n")
        self.b=self.write(self.root/"new/main.py",b"from old.main import compute_token\nprint(compute_token())\n")
        self.write(self.root/"secret.json",b'{"value":"hidden"}')
        self.write(self.root/".env",b"private")
        self.write(self.root/"skip.txt",b"excluded")
        self.write(self.root/"ignored.txt",b"excluded")
        self.write(self.root/".gitignore",b"ignored.txt\n")
        (self.root/"link.txt").symlink_to(self.write(self.home/"outside.txt",b"external"))
        self.git("init","-q")
        self.git("add","old/main.py")
        self.git("commit","-qm","Add amber")
        self.uid=projects.create(dict(root=str(self.root),exclude=["skip*"]))["id"]

    def git(self,*args):
        subprocess.run(["git","-C",str(self.root),"-c","user.email=test@localhost","-c","user.name=Fixture",
                        "-c","commit.gpgsign=false",*args],check=True)

    def test_delta_isolation_citations_and_rename(self):
        self.assertEqual(projects.sync(self.uid)["updated"],0)
        self.assertEqual(projects.listing()[0]["files"],2)
        self.assertEqual(projects.history(self.uid)["commits"][0]["title"],"Add amber")
        self.assertEqual(projects.search(self.uid,"excluded hidden external"),[])
        hit=projects.search(self.uid,"amber")[0]
        self.assertTrue(hit["tracked"])
        self.assertIn("2  ",projects.resolve(self.uid,hit["id"])["context"])
        self.assertEqual(hit["path"],"old/main.py")
        self.a.write_text("return 'violet'")
        self.assertRaises(ValueError,projects.resolve,self.uid,hit["id"])
        self.assertFalse(projects.search(self.uid,"amber"))
        self.b.rename(self.b.with_name("caller.py"))
        result=projects.sync(self.uid)
        self.assertEqual((result["updated"],result["removed"]),(2,1))
        self.assertEqual(projects.search(self.uid,"violet")[0]["path"],"old/main.py")
        self.a.unlink()
        projects.sync(self.uid)
        self.assertEqual(projects.search(self.uid,"violet"),[])

    def test_private_preview_is_bound_to_exact_evidence(self):
        packet=projects.evidence(self.uid,"amber")
        other=self.write(self.home/"second/main.py",b"violet")
        oid=projects.create(dict(root=str(other.parent)))["id"]
        self.assertRaises(ValueError,projects.resolve,oid,packet["sources"][0]["id"])
        req=dict(id=self.uid,query="amber",sources=[x["id"] for x in packet["sources"]],version=packet["version"])
        with patch.object(projects.conversation,"reply",return_value=dict(text="amber [1]")) as reply:
            projects.ask(req,lambda _:None)
            self.assertTrue(reply.call_args.args[0]["_local_only"])
            self.assertEqual(reply.call_args.args[0]["raw_messages"],packet["messages"])
            self.assertRaises(ValueError,projects.ask,dict(req,query="secret"),print)
            self.assertEqual(reply.call_count,1)

    def test_opt_in_refresh_and_exclusions(self):
        self.assertEqual(projects.watch_once(),0)
        with patch.object(projects,"start_watch"):
            projects.configure(self.uid,dict(watch=True))
        self.a.write_text("watchlink")
        projects.watch_once()
        self.assertTrue(projects.search(self.uid,"watchlink"))
        projects.configure(self.uid,dict(exclude=["old","skip*"],watch=False))
        self.assertFalse(projects.search(self.uid,"watchlink"))
        projects.remove(self.uid)
        self.assertTrue(self.a.exists())

    def test_history_questions_include_git_context(self):
        data=projects.evidence(self.uid,"What changed yesterday?")
        self.assertIn("Add amber",data["preview"])
        self.assertIn("old/main.py",data["preview"])
        ids=[s["id"] for s in data["sources"]]
        self.assertEqual(data["version"],projects.evidence(self.uid,"What changed yesterday?",ids)["version"])

    def test_page_and_line_numbers(self):
        with patch.object(projects.conversation,"pdf_text",return_value="first\fsecond\nparagraph"):
            rows=list(projects._chunks(b"%PDF","manual.pdf"))
        self.assertEqual(rows[1],(1,2,2,"second\nparagraph"))
        self.assertFalse(project_files.allowed("../config.py",[]))
        self.assertFalse(project_files.allowed("sub/.ssh/file.py",[]))
