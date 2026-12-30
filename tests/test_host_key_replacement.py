"""Changed SSH identities require explicit, narrowly scoped approval."""

import asyncio
from dataclasses import replace

import asyncssh
import pytest

from pint_terminal.models import Host
from pint_terminal.transfers import TransferClient
from pint_terminal.transport import (
    ChangedHostKey, SessionWorker, _HostKeyClient, _match_known_hosts,
    connect_ssh, replace_host_key, trust_host_key,
)


def public(key):
    return key.export_public_key().decode().strip()


def change_for(path, host, new_key, address="127.0.0.1"):
    verifier = _HostKeyClient(path)
    assert not verifier.validate_host_public_key(host.address, address, host.port, new_key)
    return verifier.problem


@pytest.mark.parametrize("address,port", [("switch.example.test", 22),
                                          ("switch.example.test", 2222),
                                          ("2001:db8::1", 2222)])
def test_replace_preserves_other_endpoints_and_revocations(tmp_path, address, port):
    old, new, unrelated = [asyncssh.generate_private_key("ssh-ed25519") for _ in range(3)]
    host = Host(name="Switch", address=address, port=port)
    path = tmp_path / "known_hosts"
    trust_host_key(host, path, public(old))
    retained = (f"other-switch {public(unrelated)}\n"
                f"[{address}]:2200 {public(old)}\n"
                f"@revoked unrelated {public(new)}\n")
    with path.open("a") as file:
        file.write(retained)
    before = path.read_bytes()
    change = change_for(path, host, new, address if ":" in address else "127.0.0.1")
    assert isinstance(change, ChangedHostKey)
    assert change.fingerprint == new.get_fingerprint()
    assert change.previous_fingerprints == (old.get_fingerprint(),)
    assert path.read_bytes() == before  # Detection alone never changes trust.
    replace_host_key(host, path, change)
    assert retained in path.read_text()
    keys = _match_known_hosts(path, address, "", port)[0]
    assert new.convert_to_public() in keys and old.convert_to_public() not in keys


def test_replacement_preserves_alias_and_narrows_port_fallback(tmp_path):
    old, new = [asyncssh.generate_private_key("ssh-ed25519") for _ in range(2)]
    path = tmp_path / "known_hosts"
    path.write_text(f"switch.example.test,alias.example.test {public(old)}\n")
    host = Host(name="Switch", address="switch.example.test")
    replace_host_key(host, path, change_for(path, host, new))
    assert _match_known_hosts(path, "alias.example.test", "", 22)[0] == [old.convert_to_public()]
    assert _match_known_hosts(path, host.address, "", 22)[0] == [new.convert_to_public()]
    path.write_text(f"switch.example.test {public(old)}\n")
    host.port = 2222
    replace_host_key(host, path, change_for(path, host, new))
    assert _match_known_hosts(path, host.address, "", 22)[0] == [old.convert_to_public()]
    assert _match_known_hosts(path, host.address, "", 2222)[0] == [new.convert_to_public()]


@pytest.mark.parametrize("mutation", ["trust", "host", "port", "key", "fingerprint"])
def test_stale_or_changed_approval_cannot_replace_trust(tmp_path, mutation):
    old, new = [asyncssh.generate_private_key("ssh-ed25519") for _ in range(2)]
    host = Host(name="Switch", address="switch.example.test")
    path = tmp_path / "known_hosts"
    trust_host_key(host, path, public(old))
    change = change_for(path, host, new)
    if mutation == "trust":
        path.write_text(path.read_text() + "# Changed while prompt was open\n")
    elif mutation == "host":
        host = replace(host, address="different.example.test")
    elif mutation == "port":
        host = replace(host, port=2222)
    elif mutation == "key":
        change.public_key = public(old)
    else:
        change.fingerprint = old.get_fingerprint()
    before = path.read_bytes()
    with pytest.raises(ValueError):
        replace_host_key(host, path, change)
    assert path.read_bytes() == before


@pytest.mark.parametrize("pattern", ["*.example.test", "192.0.2.0/24"])
def test_shared_patterns_remain_blocked(tmp_path, pattern):
    old, new = [asyncssh.generate_private_key("ssh-ed25519") for _ in range(2)]
    host = Host(name="Switch", address="switch.example.test", port=2222)
    path = tmp_path / "known_hosts"
    path.write_text(f"{pattern} {public(old)}\n")
    before = path.read_bytes()
    change = change_for(path, host, new, address="192.0.2.10")
    assert isinstance(change, ChangedHostKey)
    assert not change.public_key
    assert "shared SSH trust pattern" in str(change)
    with pytest.raises(ValueError):
        replace_host_key(host, path, change)
    assert path.read_bytes() == before


@pytest.mark.parametrize("marker", ["@revoked", "@cert-authority"])
def test_revoked_and_authority_keys_cannot_be_replaced(tmp_path, marker):
    old, new = [asyncssh.generate_private_key("ssh-ed25519") for _ in range(2)]
    host = Host(name="Switch", address="switch.example.test")
    path = tmp_path / "known_hosts"
    path.write_text(f"switch.example.test {public(old)}\n{marker} switch.example.test {public(new)}\n")
    before = path.read_bytes()
    change = change_for(path, host, new)
    assert isinstance(change, ChangedHostKey) and not change.public_key
    with pytest.raises(ValueError):
        replace_host_key(host, path, change)
    assert path.read_bytes() == before


def test_atomic_replace_failure_preserves_original(tmp_path, monkeypatch):
    old, new = [asyncssh.generate_private_key("ssh-ed25519") for _ in range(2)]
    host = Host(name="Switch", address="switch.example.test")
    path = tmp_path / "known_hosts"
    trust_host_key(host, path, public(old))
    change = change_for(path, host, new)
    before = path.read_bytes()
    def fail(*_):
        raise OSError("Cannot replace file")
    monkeypatch.setattr("pint_terminal.transport.os.replace", fail)
    with pytest.raises(OSError, match="Cannot replace"):
        replace_host_key(host, path, change)
    assert path.read_bytes() == before
    assert not list(tmp_path.glob(".known-hosts-*"))


@pytest.mark.parametrize("revocation_name", ["switch.example.test", "127.0.0.1"])
def test_port_pin_cannot_bypass_unported_revocation(tmp_path, revocation_name):
    old, new, revoked = [asyncssh.generate_private_key("ssh-ed25519") for _ in range(3)]
    host = Host(name="Switch", address="switch.example.test", port=2222)
    path = tmp_path / "known_hosts"
    path.write_text(f"switch.example.test {public(old)}\n"
                    f"@revoked {revocation_name} {public(revoked)}\n")
    replace_host_key(host, path, change_for(path, host, new))
    matched = _match_known_hosts(path, host.address, "127.0.0.1", host.port)
    assert revoked.convert_to_public() in matched[2]
    rejected = change_for(path, host, revoked)
    assert isinstance(rejected, ChangedHostKey) and not rejected.public_key
    assert "revoked" in str(rejected)


@pytest.mark.asyncio
async def test_worker_prompts_once_without_automatic_reconnect(tmp_path):
    old, new = [asyncssh.generate_private_key("ssh-ed25519") for _ in range(2)]
    host = Host(name="Switch", address="switch.example.test", auto_reconnect=True)
    path = tmp_path / "known_hosts"
    trust_host_key(host, path, public(old))
    change = change_for(path, host, new)
    worker = SessionWorker(host, path)
    attempts, approvals, errors = [], [], []
    async def changed():
        attempts.append(1)
        raise change
    worker._session = changed
    worker.changed_host_key.connect(approvals.append)
    worker.error.connect(errors.append)
    await asyncio.wait_for(worker._run_sessions(), 1)
    assert attempts == [1] and approvals == [change] and errors == []
    assert worker._writer is None
    assert worker._final_status == "Host key replacement approval required"


@pytest.mark.asyncio
@pytest.mark.parametrize("protocol", ["ssh", "sftp"])
@pytest.mark.parametrize("address", ["localhost", "127.0.0.1"])
@pytest.mark.parametrize("types", [("ssh-ed25519", "ssh-ed25519"), ("ssh-rsa", "ssh-ed25519"), ("ssh-ed25519", "ssh-rsa"),
                                   ("ssh-rsa", "ecdsa-sha2-nistp256"), ("ssh-rsa", "ssh-dss")], ids=" to ".join)
async def test_changed_live_server_connects_only_after_replacement(tmp_path, protocol, address, types):
    old, new = [asyncssh.generate_private_key(name) for name in types]
    authenticated = []
    class Server(asyncssh.SSHServer):
        def begin_auth(self, username):
            authenticated.append(username)
            return False
    root = tmp_path / "remote"
    root.mkdir()
    (root / "sample.bin").write_bytes(b"changed key transfer\x00\xff")
    server = await asyncssh.create_server(Server, "127.0.0.1", 0, server_host_keys=[new],
        server_host_key_algs=[types[1]] if types[1] == "ssh-dss" else (),
        sftp_factory=lambda channel: asyncssh.SFTPServer(channel, chroot=str(root)))
    host = Host(name="Switch", address=address, port=server.get_port(), protocol=protocol, username="tester")
    path = tmp_path / "known_hosts"
    trust_host_key(host, path, public(old))
    async def connect():
        if protocol == "ssh":
            connection = await connect_ssh(host, path)
            connection.close()
            await connection.wait_closed()
        else:
            def transfer():
                with TransferClient(host, path) as client:
                    client.download("sample.bin", tmp_path / "download.bin")
            await asyncio.to_thread(transfer)
    try:
        with pytest.raises(ChangedHostKey) as error:
            await connect()
        assert authenticated == []
        assert error.value.fingerprint == new.get_fingerprint()
        assert error.value.previous_fingerprints == (old.get_fingerprint(),)
        replace_host_key(host, path, error.value)
        await connect()
        assert authenticated == ["tester"]
        if protocol == "sftp":
            assert (tmp_path / "download.bin").read_bytes() == (root / "sample.bin").read_bytes()
    finally:
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
@pytest.mark.parametrize("saved", ["ssh-rsa", "ecdsa-sha2-nistp256", "ssh-ed25519"])
async def test_a_saved_key_is_still_preferred_to_other_types(tmp_path, saved):
    keys = {name: asyncssh.generate_private_key(name) for name in ("ssh-ed25519", "ecdsa-sha2-nistp256", "ssh-rsa")}
    server = await asyncssh.create_server(asyncssh.SSHServer, "127.0.0.1", 0, server_host_keys=list(keys.values()))
    host = Host(name="Switch", address="127.0.0.1", port=server.get_port(), username="tester")
    path = tmp_path / "known_hosts"
    trust_host_key(host, path, public(keys[saved]))
    try:
        with pytest.raises(asyncssh.PermissionDenied):
            await connect_ssh(host, path)
    finally:
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_plain_key_from_a_host_with_a_trusted_authority_is_blocked(tmp_path):
    authority, key = [asyncssh.generate_private_key("ssh-ed25519") for _ in range(2)]
    server = await asyncssh.create_server(asyncssh.SSHServer, "127.0.0.1", 0, server_host_keys=[key])
    host = Host(name="Switch", address="127.0.0.1", port=server.get_port(), username="tester")
    path = tmp_path / "known_hosts"
    path.write_text(f"@cert-authority [127.0.0.1]:{host.port} {public(authority)}\n")
    try:
        with pytest.raises(ChangedHostKey, match="trusted authority") as error:
            await connect_ssh(host, path)
        assert not error.value.public_key
    finally:
        server.close()
        await server.wait_closed()
