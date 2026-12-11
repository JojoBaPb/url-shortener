from app import security


def test_new_secrets_are_long_and_different():
    secrets = {security.new_secret() for _ in range(100)}
    assert len(secrets) == 100
    assert all(len(s) >= 40 for s in secrets)


def test_fingerprint_is_stable_and_not_the_secret():
    fingerprint = security.hash_secret("my-secret")
    assert fingerprint == security.hash_secret("my-secret")
    assert "my-secret" not in fingerprint
    assert len(fingerprint) == 64


def test_matching():
    stored = security.hash_secret("right")
    assert security.secret_matches("right", stored)
    assert not security.secret_matches("wrong", stored)


def test_the_pepper_changes_every_fingerprint(monkeypatch):
    before = security.hash_secret("same-secret")
    monkeypatch.setattr(security.settings, "secret_pepper", "a-different-pepper")
    assert security.hash_secret("same-secret") != before
