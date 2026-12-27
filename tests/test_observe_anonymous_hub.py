"""Offline fake-provider tests; no network, credentials or real records."""
import json
import unittest
from urllib.parse import urlsplit, parse_qs
from unittest import mock
from tools import observe_anonymous_hub as mod

ID="SZLHOLDINGS/SYNTHETIC_CANARY"
SHA="a"*40
ALT="b"*40

def row(ident=ID,revision=SHA,gated=False,private=False):
    return dict(id=ident,sha=revision,gated=gated,private=private,unused="synthetic-sensitive-marker")

def next_link(kind, limit=100, cursor="x", extra="", host="huggingface.co"):
    sort="&sort=trendingScore&direction=-1" if kind=="kernels" else ""
    return '<https://'+host+'/api/'+kind+'?author=SZLHOLDINGS&limit='+str(limit)+'&full=true&cursor='+cursor+sort+extra+'>; rel="next"'

class Fake:
    def __init__(self):
        self.calls=[]
        self.list_count={}
        self.detail_count={}
        self.modify_list=lambda k,n,d,l:(d,l)
        self.modify_detail=lambda k,n,d,l:(d,l)
    def __call__(self,url,timeout):
        self.calls.append(url)
        assert 0<timeout<=15
        p=urlsplit(url)
        assert p.scheme=="https" and p.netloc=="huggingface.co"
        parts=p.path.split("/"); kind=parts[2]
        if len(parts)==3:
            self.list_count[kind]=self.list_count.get(kind,0)+1
            doc=[row()]
            if kind=="spaces":doc[0].pop("gated")
            doc,links=self.modify_list(kind,self.list_count[kind],doc,[])
        else:
            self.detail_count[kind]=self.detail_count.get(kind,0)+1
            assert len(parts)==7 and parts[5]=="revision"
            doc,links=self.modify_detail(kind,self.detail_count[kind],row(parts[3]+"/"+parts[4],parts[6]),[])
        return (doc if type(doc) is bytes else json.dumps(doc).encode()),links

class Tests(unittest.TestCase):
    def rejected(self,f,**kw):
        out=mod.observe_public_hub(f,**kw)
        self.assertEqual(out["result"],"OBSERVATION_REJECTED")
        self.assertEqual(out["status"],"HOLD")
        self.assertFalse(out["publication_authority"])
        self.assertNotIn("counts",out)
        self.assertNotIn(ID,repr(out))
        self.assertNotIn("synthetic-sensitive-marker",repr(out))
    def test_positive_typed_homonym(self):
        f=Fake();out=mod.observe_public_hub(f)
        self.assertEqual(out["result"],"TYPED_READBACKS_MATCHED")
        self.assertEqual(out["counts"],dict.fromkeys(mod.KINDS,1))
        self.assertEqual(out["status"],"HOLD")
        self.assertFalse(out["publication_authority"])
        self.assertNotIn(ID,repr(out))
        self.assertEqual(len(f.calls),16)
    def test_valid_cursor_reconstructed(self):
        f=Fake()
        def change(k,n,d,l):
            if n%2:return d,[next_link(k,100 if n==1 else 50,"xy%2Bz")]
            d[0]["id"]+="-2";return d,l
        f.modify_list=change
        self.assertEqual(mod.observe_public_hub(f)["counts"],dict.fromkeys(mod.KINDS,2))
        for request in [u for u in f.calls if "cursor=" in u]:
            self.assertEqual(parse_qs(urlsplit(request).query)["cursor"],["xy+z"])
    def test_duplicate_typed(self):
        f=Fake();f.modify_list=lambda k,n,d,l:(d+d,l);self.rejected(f)
        self.assertEqual(len(f.calls),1)
    def test_cursor_cycle(self):
        f=Fake()
        def change(k,n,d,l):
            d[0]["id"]+="-"+str(n);return d,[next_link(k)]
        f.modify_list=change;self.rejected(f);self.assertEqual(len(f.calls),2)
    def test_cross_origin_userinfo_port(self):
        for host in ["evil.invalid","user@huggingface.co","huggingface.co:443","huggingface.co.evil.invalid"]:
            f=Fake();f.modify_list=lambda k,n,d,l:(d,[next_link(k,host=host)])
            self.rejected(f);self.assertEqual(len(f.calls),1)
    def test_scope_and_duplicate_param(self):
        for transform in [lambda x:x.replace("author=SZLHOLDINGS","author=OTHER"),
                          lambda x:x.replace("limit=100","limit=99"),
                          lambda x:x.replace("full=true","full=false"),
                          lambda x:x.replace("/api/models","/api/datasets"),
                          lambda x:x.replace("cursor=x","cursor=x&author=OTHER"),
                          lambda x:x.replace("cursor=x","cursor=x&extra=1")]:
            f=Fake();f.modify_list=lambda k,n,d,l:(d,[transform(next_link(k))])
            self.rejected(f);self.assertEqual(len(f.calls),1)
    def test_kernel_sort_pinned(self):
        f=Fake()
        f.modify_list=lambda k,n,d,l:(d,[next_link(k).replace("trendingScore","lastModified")] if k=="kernels" else l)
        self.rejected(f)
    def test_ambiguous_link(self):
        for links in [["a","b"],['<https://huggingface.co>; rel="prev"']]:
            f=Fake();f.modify_list=lambda k,n,d,l:(d,links);self.rejected(f)
    def test_private_missing_or_nonboolean(self):
        for value in [True,"false",0,None]:
            f=Fake();f.modify_list=lambda k,n,d,l:([row(private=value)],l);self.rejected(f)
        f=Fake()
        def missing(k,n,d,l):
            d[0].pop("private");return d,l
        f.modify_list=missing;self.rejected(f)
    def test_mixed_public_and_private_rejected_before_details(self):
        f=Fake()
        f.modify_list=lambda k,n,d,l:(d+[row(ID+"-PRIVATE",private=True)],l)
        self.rejected(f)
        self.assertFalse(f.detail_count)
    def test_bad_id(self):
        for ident in ["OTHER/model",ID+"/foo",ID+"..x",ID+"--x",ID+".git"]:
            f=Fake();f.modify_list=lambda k,n,d,l:([row(ident)],l);self.rejected(f)
    def test_invalid_sha(self):
        for sha in ["a"*39,"0"*40,"G"*40,"main"]:
            f=Fake();f.modify_list=lambda k,n,d,l:([row(revision=sha)],l);self.rejected(f)
    def test_list_revision_race(self):
        f=Fake()
        def change(k,n,d,l):
            if n==2:d[0]["sha"]=ALT
            return d,l
        f.modify_list=change;self.rejected(f)
    def test_detail_wrong_identity_revision_or_private(self):
        for changed in [row(revision=ALT),row(private=True),row(ident=ID+"-other")]:
            f=Fake();f.modify_detail=lambda k,n,d,l:(changed,l);self.rejected(f)
    def test_revocation_between_scans(self):
        f=Fake();f.modify_detail=lambda k,n,d,l:(row(private=True) if n==2 else d,l)
        self.rejected(f)
    def test_gating_changed(self):
        f=Fake();f.modify_detail=lambda k,n,d,l:(row(gated=True),l);self.rejected(f)
        f=Fake()
        def change(k,n,d,l):
            if k=="spaces" and n==2:d["gated"]="manual"
            return d,l
        f.modify_detail=change;self.rejected(f)
        f=Fake();f.modify_detail=lambda k,n,d,l:(row(gated="false"),l);self.rejected(f)
    def test_empty_kind(self):
        f=Fake();f.modify_list=lambda k,n,d,l:([],l);self.rejected(f)
    def test_json_duplicates_invalid_utf8_nan_oversize(self):
        for body in [b'{"private":false,"private":true}',b'\xff',b'[NaN]',b' '*(mod.MAX_BYTES+1)]:
            f=Fake();f.modify_list=lambda k,n,d,l:(body,l);self.rejected(f)
    def test_expired_before_call(self):
        f=Fake();self.rejected(f,clock=iter([0.0,mod.MAX_WINDOW+1]).__next__)
        self.assertEqual(len(f.calls),0)
    def test_transport_error_redaction(self):
        def fail(*args):raise mod.ObservationError(ID)
        self.rejected(fail)
    def test_direct_transport_wrong_routes_refused(self):
        for url in ["https://huggingface.co/api/models/OTHER/test/revision/"+SHA,
                    "https://huggingface.co/api/models?author=OTHER&limit=100&full=true",
                    "https://huggingface.co/api/spaces/SZLHOLDINGS/test/secrets",
                    "https://huggingface.co/api/models/SZLHOLDINGS/%2E%2E/revision/"+SHA]:
            with mock.patch.object(mod,"build_opener",side_effect=AssertionError("network")):
                with self.assertRaises(mod.ObservationError):mod.anonymous_get(url,1)
        for kind in mod.KINDS:
            mod.validate_get_url(mod.list_url(kind,100))
            mod.validate_get_url(mod.list_url(kind,50,"xyz+1"))
            mod.validate_get_url(mod.ORIGIN+"/api/"+kind+"/"+ID+"/revision/"+SHA)
    def test_no_network_synthetic_and_redirect_refusal(self):
        with mock.patch.object(mod,"build_opener",side_effect=AssertionError("network")):
            self.assertEqual(mod.observe_public_hub(Fake())["status"],"HOLD")
        with self.assertRaises(mod.ObservationError):
            mod.NoRedirect().redirect_request(None,None,302,None,None,"https://evil.invalid")
        with self.assertRaises(mod.ObservationError):mod.anonymous_get("https://evil.invalid",1)

if __name__=="__main__":unittest.main()
