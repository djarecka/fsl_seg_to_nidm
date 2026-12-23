"""Which Session or Project add_seg_data makes the FSL stats activity part of,
and which AcquisitionObject(s) it links to via -acq_filename.

Ported from the equivalent fix/tests in ReproNim/segstats_jsonld
(tests/test_session_link.py) and ReproNim/ants_seg_to_nidm. The converter never
creates a nidm:Session: with an input NIDM, the stats activity is made part of
the Session(s) the used T1w acquisition(s) belong to (acquisition object ->
prov:wasGeneratedBy -> activity -> dct:isPartOf -> Session, as bidsmri2nidm
writes it); otherwise it falls back to the input's Project(s), as before.

A subject can have several anatomical acquisitions (sessions, runs, acq-
variants) -- previously this raised RuntimeError and wrote nothing. -acq_filename
disambiguates them the same way as in segstats_jsonld/ants_seg_to_nidm.
"""
from types import SimpleNamespace

import pytest
from rdflib import BNode, Graph, Literal, Namespace, RDF, URIRef, XSD

from nidm.core import Constants
from fsl_seg_to_nidm.fsl_seg_to_nidm import add_seg_data, select_acquisition, sessions_of

NFO = Namespace("http://www.semanticdesktop.org/ontologies/2007/03/22/nfo#")
EX = Namespace("http://example.org/")
PROJECT = EX["project"]
SUBJECT_ID = "0051456"
STATS = SimpleNamespace(uri="http://example.org/entity/fslstats")


def _t1w(ses):
    return f"sub-{SUBJECT_ID}_ses-{ses}_T1w.nii.gz"


def _input_graph(sessions=("1",), add_project=True):
    """A subject with one anatomical acquisition per session label."""
    graph = Graph()
    if add_project:
        graph.add((PROJECT, RDF.type, Constants.NIDM["Project"]))
    subject = EX["agent/participant"]
    graph.add((subject, RDF.type, Constants.PROV["Agent"]))
    graph.add((subject, RDF.type, Constants.PROV["Person"]))
    graph.add((subject, URIRef(Constants.NIDM_SUBJECTID.uri),
               Literal(SUBJECT_ID, datatype=XSD.string)))

    for ses in sessions:
        session = EX[f"session/{ses}"]
        graph.add((session, RDF.type, Constants.NIDM["Session"]))
        graph.add((session, Constants.DCT["isPartOf"], PROJECT))

        acq_activity = EX[f"activity/acq-{ses}"]
        assoc = BNode()
        graph.add((acq_activity, RDF.type, Constants.NIDM["Acquisition"]))
        graph.add((acq_activity, Constants.PROV["qualifiedAssociation"], assoc))
        graph.add((assoc, Constants.PROV["agent"], subject))
        graph.add((assoc, Constants.PROV["hadRole"], Constants.SIO["Subject"]))
        graph.add((acq_activity, Constants.DCT["isPartOf"], session))

        acquisition = EX[f"acquisition/t1w-{ses}"]
        graph.add((acquisition, RDF.type, Constants.NIDM["AcquisitionObject"]))
        graph.add((acquisition, Constants.PROV["wasGeneratedBy"], acq_activity))
        graph.add((acquisition, Constants.NIDM["hadAcquisitionModality"],
                   Constants.NIDM["MagneticResonanceImaging"]))
        graph.add((acquisition, Constants.NIDM["hadImageUsageType"], Constants.NIDM["Anatomical"]))
        graph.add((acquisition, NFO["filename"], Literal(_t1w(ses))))
    return graph


def _part_of(graph):
    (activity,) = graph.objects(URIRef(STATS.uri), Constants.PROV["wasGeneratedBy"])
    return set(graph.objects(activity, Constants.DCT["isPartOf"]))


# -- select_acquisition -------------------------------------------------------

def _rows(*names):
    return [SimpleNamespace(acqObj=EX[f"acquisition/{n}"], filename=Literal(n)) for n in names]


def test_select_acquisition_single_candidate_no_name_needed():
    assert select_acquisition(_rows("a.nii.gz"), None, SUBJECT_ID) == [EX["acquisition/a.nii.gz"]]


def test_select_acquisition_multiple_candidates_no_name_left_unlinked():
    with pytest.warns(UserWarning, match="2 anatomical AcquisitionObjects"):
        assert select_acquisition(_rows("a.nii.gz", "b.nii.gz"), None, SUBJECT_ID) == []


def test_select_acquisition_named_matches_are_linked():
    rows = _rows("a.nii.gz", "b.nii.gz")
    assert select_acquisition(rows, ["b.nii.gz"], SUBJECT_ID) == [EX["acquisition/b.nii.gz"]]


def test_select_acquisition_multiple_names_link_all():
    rows = _rows("a.nii.gz", "b.nii.gz")
    assert select_acquisition(rows, ["a.nii.gz", "b.nii.gz"], SUBJECT_ID) == \
        sorted([EX["acquisition/a.nii.gz"], EX["acquisition/b.nii.gz"]])


def test_select_acquisition_unmatched_name_left_unlinked():
    with pytest.warns(UserWarning, match="0 anatomical AcquisitionObjects with file name"):
        assert select_acquisition(_rows("a.nii.gz"), ["missing.nii.gz"], SUBJECT_ID) == []


def test_select_acquisition_no_candidates_at_all():
    with pytest.warns(UserWarning, match="No anatomical AcquisitionObject"):
        assert select_acquisition([], None, SUBJECT_ID) == []


# -- sessions_of ---------------------------------------------------------------

def test_sessions_of_resolves_real_sessions():
    graph = _input_graph(sessions=("1", "2"))
    acquisitions = [EX["acquisition/t1w-1"], EX["acquisition/t1w-2"]]
    assert sessions_of(graph, acquisitions) == sorted([EX["session/1"], EX["session/2"]])


def test_sessions_of_empty_for_no_acquisitions():
    assert sessions_of(_input_graph(), []) == []


# -- add_seg_data end to end -----------------------------------------------

def test_single_session_subject_reuses_its_session_no_acq_filename_needed():
    graph = _input_graph(sessions=("1",))
    sessions_before = set(graph.subjects(RDF.type, Constants.NIDM["Session"]))

    add_seg_data(graph, SUBJECT_ID, STATS, add_to_nidm=True)

    assert set(graph.subjects(RDF.type, Constants.NIDM["Session"])) == sessions_before
    assert _part_of(graph) == {EX["session/1"]}


def test_multisession_subject_without_acq_filename_is_left_unlinked_and_falls_back_to_project():
    graph = _input_graph(sessions=("1", "2"))

    with pytest.warns(UserWarning, match="2 anatomical AcquisitionObjects"):
        add_seg_data(graph, SUBJECT_ID, STATS, add_to_nidm=True)

    assert _part_of(graph) == {PROJECT}


def test_multisession_subject_with_acq_filename_uses_the_named_session():
    graph = _input_graph(sessions=("1", "2"))

    add_seg_data(graph, SUBJECT_ID, STATS, add_to_nidm=True, acq_filename=[_t1w("2")])

    assert _part_of(graph) == {EX["session/2"]}


# -- CLI guard ----------------------------------------------------------------

def test_acq_filename_without_nidm_is_a_cli_error(monkeypatch, capsys):
    """-acq_filename only resolves acquisitions in an existing input graph; a
    new document (-o without -n) has none to link to. Same guard as
    segstats_jsonld/ants_seg_to_nidm."""
    import sys
    from fsl_seg_to_nidm.fsl_seg_to_nidm import main

    monkeypatch.setattr(sys, "argv", [
        "fsl_seg_to_nidm.py", "-f", "stats.json", "-subjid", "001",
        "-o", "out.ttl", "-acq_filename", "sub-001_T1w.nii.gz",
    ])
    with pytest.raises(SystemExit):
        main()
    assert "-acq_filename requires -n/--nidm" in capsys.readouterr().err
