"""FF round FF6j: CipherWard's E15 note stands. read_url took "https://www." and "https://www", whose host EOM's site tie (host_of in EOM's journey) reads as empty: no leading "www.",
no trailing dot, and a host of only "www" is no host. read_url now refuses an address whose host is empty by the same reading, and takes every other address as typed."""
import pytest

from coreforged_mcp import cfmcp_gate as gate


@pytest.mark.parametrize("address", ["https://www.", "https://www", "https://www..", "HTTPS://WWW.", "http://www.:8080/path", "https://www.www", "https://www./x?y=1", "https://."])
def test_an_address_whose_host_is_empty_once_www_and_a_trailing_dot_are_off_is_refused(address):
    assert gate.read_url(address) is None


@pytest.mark.parametrize("address", ["https://www.example.com", "https://example.com.", "https://www.com", "http://localhost:8000/x", "https://shop.example.co.uk/path?q=1",
                                     "https://www.example.com./"])
def test_an_address_with_a_host_is_still_taken_as_typed(address):
    assert gate.read_url(address) == address
