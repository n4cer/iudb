import pytest


@pytest.fixture
def make_user(db, django_user_model):
    def factory(username="spieler", role="member", password="ein-sicheres-passwort"):
        user = django_user_model.objects.create_user(username=username, password=password, role=role)
        user.raw_password = password
        return user

    return factory


@pytest.fixture
def member(make_user):
    return make_user("mitglied", "member")


@pytest.fixture
def admin_user(make_user):
    return make_user("chef", "admin")


@pytest.fixture
def leader(make_user):
    """A member with an in-game rank that may lead: they see everybody's plans and set team goals."""
    user = make_user("hc", "member")
    user.game_rank = user.GameRank.HC
    user.save()
    return user


@pytest.fixture
def guest(make_user):
    return make_user("gast", "guest")


@pytest.fixture
def member_client(client, member):
    client.force_login(member)
    return client


@pytest.fixture
def admin_client(client, admin_user):
    client.force_login(admin_user)
    return client
