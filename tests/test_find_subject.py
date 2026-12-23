"""Tests for find_subject(), ported from the identical function and test
intent in ReproNim/segstats_jsonld and ReproNim/ants_seg_to_nidm.

These cover behaviors the old inline subject-matching code never had: the
http://-IRI variant, untyped/non-prov:Agent subject nodes, disambiguating
between several same-id agents by acquisition ownership, and --forcenidm
refusing to silently orphan stats when the input *has* subjects but none
matches (it previously created a detached new agent in exactly that case).
"""
from rdflib import BNode, Graph, Literal, Namespace, RDF, URIRef, XSD

import pytest

from nidm.core import Constants
from fsl_seg_to_nidm.fsl_seg_to_nidm import (
    NIDM_SUBJECTID_URI,
    SubjectLookupError,
    find_subject,
    normalise_subject_id,
)

EX = Namespace("http://example.org/")
NDAR_HTTPS = URIRef(NIDM_SUBJECTID_URI)
NDAR_HTTP = URIRef(NIDM_SUBJECTID_URI.replace("https://", "http://", 1))


def _agent(graph, node, subject_id, predicate=NDAR_HTTPS, rdf_type=None):
    if rdf_type is not None:
        for t in (rdf_type if isinstance(rdf_type, (list, tuple)) else [rdf_type]):
            graph.add((node, RDF.type, t))
    graph.add((node, predicate, Literal(subject_id, datatype=XSD.string)))
    return node


def _link_anatomical_acquisition(graph, agent, acq_name="acq"):
    activity = EX[f"activity/{acq_name}"]
    assoc = BNode()
    graph.add((activity, RDF.type, Constants.NIDM["Acquisition"]))
    graph.add((activity, Constants.PROV["qualifiedAssociation"], assoc))
    graph.add((assoc, Constants.PROV["agent"], agent))
    acquisition = EX[f"acquisition/{acq_name}"]
    graph.add((acquisition, RDF.type, Constants.NIDM["AcquisitionObject"]))
    graph.add((acquisition, Constants.PROV["wasGeneratedBy"], activity))
    graph.add((acquisition, Constants.NIDM["hadAcquisitionModality"], Constants.NIDM["MagneticResonanceImaging"]))
    graph.add((acquisition, Constants.NIDM["hadImageUsageType"], Constants.NIDM["Anatomical"]))


# -- normalise_subject_id -------------------------------------------------------

@pytest.mark.parametrize(
    "given,other",
    [
        pytest.param("sub-001", "001", id="sub-prefix"),
        pytest.param("0051456", "51456", id="leading-zeros"),
        pytest.param("sub-0051456", "51456", id="both"),
        pytest.param("00", "0", id="all-zeros"),
    ],
)
def test_normalise_subject_id_treats_these_as_equal(given, other):
    assert normalise_subject_id(given) == normalise_subject_id(other)


# -- basic matching, including the http:// IRI variant and non-Agent typing --

def test_finds_agent_under_https_ndar_iri():
    g = Graph()
    agent = _agent(g, EX["p1"], "51456", predicate=NDAR_HTTPS, rdf_type=[Constants.PROV["Agent"]])
    assert find_subject(g, "51456") == agent


def test_finds_subject_under_http_ndar_iri_variant():
    g = Graph()
    agent = _agent(g, EX["p1"], "51456", predicate=NDAR_HTTP, rdf_type=[Constants.PROV["Agent"]])
    assert find_subject(g, "51456") == agent


def test_finds_untyped_node_with_subject_id():
    """A node with no rdf:type at all is still a subject, not invisible to the lookup."""
    g = Graph()
    agent = _agent(g, EX["p1"], "51456")  # no rdf_type given
    assert find_subject(g, "51456") == agent


def test_finds_node_typed_only_nidm_subject():
    g = Graph()
    agent = _agent(g, EX["p1"], "51456", rdf_type=[Constants.NIDM["Subject"]])
    assert find_subject(g, "51456") == agent


# -- disambiguation between several agents sharing the same stored id --------

def test_several_agents_same_id_disambiguated_by_acquisition_ownership():
    g = Graph()
    scan_owner = _agent(g, EX["p-scan"], "51456", rdf_type=[Constants.PROV["Agent"]])
    _agent(g, EX["p-assessment"], "51456", rdf_type=[Constants.PROV["Agent"]])
    _link_anatomical_acquisition(g, scan_owner)
    assert find_subject(g, "51456") == scan_owner


def test_several_agents_same_id_none_owns_acquisition_is_an_error():
    g = Graph()
    _agent(g, EX["p1"], "51456", rdf_type=[Constants.PROV["Agent"]])
    _agent(g, EX["p2"], "51456", rdf_type=[Constants.PROV["Agent"]])
    with pytest.raises(SubjectLookupError, match="none of them owns"):
        find_subject(g, "51456")


def test_several_agents_different_stored_ids_is_an_error():
    """Match only after normalisation (e.g. 'sub-01' and '001') -- may be
    different participants, so this refuses rather than picks one."""
    g = Graph()
    _agent(g, EX["p1"], "sub-01", rdf_type=[Constants.PROV["Agent"]])
    _agent(g, EX["p2"], "001", rdf_type=[Constants.PROV["Agent"]])
    with pytest.raises(SubjectLookupError, match="stored subject IDs"):
        find_subject(g, "01")


# -- forceagent: only orphans a new subject when the input has NONE at all --

def test_forcenidm_does_not_orphan_stats_when_other_subjects_exist():
    """The input has subjects, just not a match for this one -- refuses,
    with or without forceagent, rather than silently detaching the stats
    onto a new agent (the bug this exact pattern fixed upstream)."""
    g = Graph()
    _agent(g, EX["other"], "99999", rdf_type=[Constants.PROV["Agent"]])
    with pytest.raises(SubjectLookupError, match="has subject IDs"):
        find_subject(g, "51456", forceagent=True)


def test_forcenidm_returns_none_when_input_has_no_subjects_at_all():
    g = Graph()
    assert find_subject(g, "51456", forceagent=True) is None


def test_no_forcenidm_raises_when_input_has_no_subjects_at_all():
    g = Graph()
    with pytest.raises(SubjectLookupError, match="no subject agents"):
        find_subject(g, "51456", forceagent=False)


def test_created_agents_do_not_count_as_input_subjects():
    """An agent the caller already created this run (e.g. a prior -csv row)
    doesn't make a later miss look like 'the input has subjects'."""
    g = Graph()
    created = EX["created-earlier"]
    _agent(g, created, "11111", rdf_type=[Constants.PROV["Agent"]])
    assert find_subject(g, "51456", forceagent=True, created_agents={created}) is None
