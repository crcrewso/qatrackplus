"""The Active Directory and Windows Integrated Authentication sign-in fixes, driven against a stand-in directory.

See ``ldap_fake.py`` for what the stand-in does and does not prove.
"""

import pytest

# python-ldap comes with the `ldap` and `mssql` extras, so these skip without it.
ldap = pytest.importorskip("ldap")

from django.conf import settings as django_settings  # noqa: E402
from django.contrib.auth.models import Group, User  # noqa: E402
from django.test import TestCase  # noqa: E402
from django.test.utils import override_settings  # noqa: E402

from qatrack.accounts import backends  # noqa: E402
from qatrack.accounts.backends import (  # noqa: E402
    ActiveDirectoryGroupMembershipSSLBackend as ADBackend,
)
from qatrack.accounts.models import ActiveDirectoryGroupMap, DefaultGroup  # noqa: E402
from qatrack.accounts.tests.ldap_fake import FakeDirectory, FakeUser  # noqa: E402


@override_settings(
    AD_NT4_DOMAIN="EXAMPLE",
    AD_SEARCH_DN="DC=example,DC=com",
    AD_LDAP_URL="ldap://ad.example.com:389",
    AD_CLEAN_USERNAME=None,
    AD_CLEAN_USERNAME_STRING="",
    CLEAN_USERNAME_STRING="",
    AD_CERT_FILE="",
    AD_MIRROR_GROUPS=False,
)
class ADTestCase(TestCase):
    """Shared fixtures and the one-attempt helper.

    The settings above are pinned rather than inherited because the shipped
    defaults are all empty strings - with AD_NT4_DOMAIN unset the bind DN comes
    out as "jdoe@", which proves nothing about what a configured site sends.
    """

    def setUp(self):
        self.jdoe = FakeUser(
            "jdoe",
            "s3cret",
            email="jdoe@example.com",
            surname="Doe",
            given_name="Jane",
            groups=["Physics"],
        )

    def attempt(self, username, password, users=None, **directory_kwargs):
        """One sign-in attempt. Returns ``(user_or_None, directory)``.

        The backend is constructed *inside* the patch, because its ``__init__``
        is where ``ldap.set_option`` is called - that is the only place
        AD_CERT_FILE is read, so a backend built outside the patch would make
        that setting untestable.
        """
        directory = FakeDirectory(
            users if users is not None else [self.jdoe],
            # The lazy settings object, so each FakeUser attribute lookup reads
            # whatever override_settings has in force at that moment.
            settings=django_settings,
            **directory_kwargs,
        )
        with directory.patch():
            backend = ADBackend()
            user = backend.authenticate(None, username=username, password=password)
        return user, directory


class TestADSessionUser(TestCase):
    """``get_user`` is what keeps a session signed in on every later request."""

    def test_an_active_user_keeps_their_session(self):
        user = User.objects.create(username="jdoe")
        assert backends.ActiveDirectoryGroupMembershipSSLBackend().get_user(user.pk) == user

    def test_a_deactivated_user_loses_their_session(self):
        user = User.objects.create(username="jdoe", is_active=False)
        assert backends.ActiveDirectoryGroupMembershipSSLBackend().get_user(user.pk) is None

    @override_settings(AUTHENTICATION_BACKENDS=["qatrack.accounts.backends.ActiveDirectoryGroupMembershipSSLBackend"])
    def test_deactivating_a_signed_in_user_signs_them_out(self):
        user = User.objects.create(username="jdoe")
        self.client.force_login(user, backend="qatrack.accounts.backends.ActiveDirectoryGroupMembershipSSLBackend")
        User.objects.filter(pk=user.pk).update(is_active=False)

        response = self.client.get("/")

        assert not response.wsgi_request.user.is_authenticated, "a deactivated AD user stayed signed in"


class TestSearchFilterEscaping(ADTestCase):

    def test_filter_characters_in_the_username_are_escaped_in_the_search(self):
        """The username is escaped, so it cannot change the filter.

        ``*`` unescaped is a wildcard: the search would match other accounts.
        The bind succeeds here, so the search is the one that is reached.
        """
        star = FakeUser("j*", "s3cret")
        _, directory = self.attempt("j*", "s3cret", users=[star])
        assert directory.connection.searches[0][2] == r"sAMAccountName=j\2a"


@override_settings(
    AD_NT4_DOMAIN="EXAMPLE",
    AD_SEARCH_DN="DC=example,DC=com",
    AD_LDAP_URL="ldap://ad.example.com:389",
    AD_LDAP_USER="qatrack-service",
    AD_LDAP_PW="service-account-value",
    AD_CERT_FILE="",
    AD_CLEAN_USERNAME=None,
    AD_CLEAN_USERNAME_STRING="",
    CLEAN_USERNAME_STRING="",
    AUTHENTICATION_BACKENDS=["qatrack.accounts.backends.WindowsIntegratedAuthenticationBackend"],
)
class TestWindowsIntegratedAuthentication(TestCase):
    """The backend that does not authenticate anybody.

    IIS with Windows Integrated Authentication has already established who the
    person is and hands QATrack+ the username. This backend trusts it - there
    is no password, and no bind on the user's behalf. What it uses LDAP for is
    a *lookup*: a service account binds to fetch the new user's name and email.

    The fake implements ``bind_s`` for it as well as ``simple_bind_s``.
    """

    SERVICE = "qatrack-service"

    def setUp(self):
        self.jdoe = FakeUser(
            "jdoe", "irrelevant",
            email="jdoe@example.com", surname="Doe", given_name="Jane",
            groups=["Physics"],
        )
        # The service account exists in the directory and is what binds.
        self.service = FakeUser(self.SERVICE, "service-account-value")

    def attempt(self, username, users=None, **directory_kwargs):
        directory = FakeDirectory(
            users if users is not None else [self.jdoe, self.service],
            settings=django_settings,
            **directory_kwargs,
        )
        with directory.patch():
            backend = backends.WindowsIntegratedAuthenticationBackend()
            user = backend.authenticate(None, username=username)
        return user, directory

    def test_a_deactivated_account_is_refused_without_a_lookup(self):
        User.objects.create(username="jdoe", email="old@example.com", is_active=False)

        user, directory = self.attempt("jdoe")

        assert user is None, "a deactivated account was returned"
        assert directory.initialize_calls == [], "a deactivated account was looked up"
        assert User.objects.get(username="jdoe").email == "old@example.com"

    # --- the happy path -----------------------------------------------------

    def test_a_trusted_username_creates_an_account_with_its_directory_profile(self):
        user, _ = self.attempt("jdoe")

        assert user is not None, "a username the web server vouched for was refused"
        assert user.username == "jdoe"
        assert user.email == "jdoe@example.com"
        assert user.first_name == "Jane"
        assert user.last_name == "Doe"

    def test_the_service_account_connection_is_unbound(self):
        _, directory = self.attempt("jdoe")
        assert directory.connection.unbound, "the lookup left the service-account connection open"

    def test_the_profile_is_text_not_bytes(self):
        """LDAP returns bytes; undecoded, Django saves the text "b'jdoe@...'"."""
        user, _ = self.attempt("jdoe")
        for field in ("email", "first_name", "last_name"):
            value = getattr(user, field)
            assert isinstance(value, str), "%s is %r" % (field, value)
            assert not value.startswith("b'"), "%s kept its bytes repr: %r" % (field, value)

    def test_the_new_account_is_unprivileged_and_has_no_local_password(self):
        """A trusted-header backend must not mint a usable password."""
        user, _ = self.attempt("jdoe")
        assert not user.is_staff and not user.is_superuser
        assert not user.has_usable_password()

    def test_the_lookup_binds_as_the_service_account_not_as_the_user(self):
        """The whole point: nobody supplied the user's password.

        If this ever bound as the person signing in it would need a credential
        it does not have, and the bind would fail for every user.
        """
        _, directory = self.attempt("jdoe")
        bound_as = [who for who, _cred in directory.connection.binds]
        assert bound_as == ["%s@EXAMPLE" % self.SERVICE], bound_as

    def test_the_search_is_for_the_supplied_username(self):
        _, directory = self.attempt("jdoe")
        base, _scope, filterstr, _attrs = directory.connection.searches[0]
        assert base == "DC=example,DC=com"
        assert filterstr == "%s=jdoe" % django_settings.AD_LU_ACCOUNT_NAME

    def test_filter_characters_in_the_username_are_escaped_in_the_search(self):
        """The web server's username is escaped before it reaches the filter."""
        _, directory = self.attempt("j*)(cn=*")
        _base, _scope, filterstr, _attrs = directory.connection.searches[0]
        assert filterstr == r"%s=j\2a\29\28cn=\2a" % django_settings.AD_LU_ACCOUNT_NAME

    def test_a_directory_user_with_no_mail_or_names_gets_an_account(self):
        """A real directory leaves out attributes a user does not have.

        Service accounts and users without a mailbox are the usual cases. A
        missing attribute used to be stored as None, and the save raised a
        NOT NULL error: a server error, and an account with no profile.
        """
        bare = FakeUser("svc-scanner", "irrelevant", email=None, surname=None, given_name=None)
        user, _ = self.attempt("svc-scanner", users=[bare, self.service])

        assert user is not None, "a directory user with no mail was refused"
        assert (user.email, user.first_name, user.last_name) == ("", "", "")

    # --- an existing account does not touch the directory -------------------

    def test_a_returning_user_is_looked_up_once_and_updated(self):
        """Each sign-in refreshes name, email and groups, as the Active Directory backend does (one lookup)."""
        User.objects.create(username="jdoe", email="old@example.com")
        user, directory = self.attempt("jdoe")

        assert user is not None and user.username == "jdoe"
        assert len(directory.initialize_calls) == 1, "a returning user should be looked up once"
        assert user.email == "jdoe@example.com" and user.first_name == "Jane"

    def test_an_empty_directory_attribute_keeps_what_a_returning_user_has(self):
        User.objects.create(username="bare", email="kept@example.com", first_name="Kept")
        user, _ = self.attempt("bare", users=[FakeUser("bare", "x"), self.service])

        assert user.email == "kept@example.com" and user.first_name == "Kept"

    def test_a_failed_lookup_still_signs_a_returning_user_in_unchanged(self):
        returning = User.objects.create(username="jdoe", email="old@example.com")
        returning.groups.add(Group.objects.create(name="Already"))
        user, _ = self.attempt("jdoe", server_down=True)

        assert user is not None, "a returning user was refused because the directory was down"
        assert user.email == "old@example.com"
        assert [g.name for g in user.groups.all()] == ["Already"]

    # --- groups (crane's W3 probe on c#47, 2026-12-09: Windows sign-in gave no groups at all) ---

    def test_a_new_user_gets_default_mapped_and_same_named_groups(self):
        default = Group.objects.create(name="Everyone")
        DefaultGroup.objects.create(group=default)
        mapped = Group.objects.create(name="Physicists")
        ActiveDirectoryGroupMap.objects.create(ad_group="Physics").groups.add(mapped)
        same_named = Group.objects.create(name="Physics")

        user, _ = self.attempt("jdoe")

        assert set(user.groups.all()) == {default, mapped, same_named}

    def test_mirror_groups_creates_a_group_per_directory_group(self):
        with override_settings(AD_MIRROR_GROUPS=True):
            user, _ = self.attempt("jdoe")

        assert "Physics" in {g.name for g in user.groups.all()}

    def test_a_returning_user_gains_new_groups_and_keeps_the_ones_they_have(self):
        returning = User.objects.create(username="jdoe")
        kept = Group.objects.create(name="Set by hand")
        returning.groups.add(kept)
        mapped = Group.objects.create(name="Physicists")
        ActiveDirectoryGroupMap.objects.create(ad_group="Physics").groups.add(mapped)

        user, _ = self.attempt("jdoe")

        assert set(user.groups.all()) == {kept, mapped}

    # --- qualifying groups, an option for admins (WIA_ENFORCE_QUALIFYING_GROUPS, c#47) ---

    def qualifying(self, ad_group):
        ActiveDirectoryGroupMap.objects.create(ad_group=ad_group, account_qualifier=True)

    def test_qualifying_groups_are_ignored_by_default(self):
        self.qualifying("Therapy")
        user, _ = self.attempt("jdoe")
        assert user is not None, "qualifying groups refused a Windows user with the option off"

    @override_settings(WIA_ENFORCE_QUALIFYING_GROUPS=True)
    def test_enforced_a_new_user_outside_the_qualifying_groups_is_refused(self):
        self.qualifying("Therapy")
        user, _ = self.attempt("jdoe")
        assert user is None, "a user in no qualifying group was signed in"

    @override_settings(WIA_ENFORCE_QUALIFYING_GROUPS=True)
    def test_enforced_a_returning_user_outside_the_qualifying_groups_is_refused(self):
        User.objects.create(username="jdoe")
        self.qualifying("Therapy")
        user, _ = self.attempt("jdoe")
        assert user is None, "a returning user in no qualifying group was signed in"

    @override_settings(WIA_ENFORCE_QUALIFYING_GROUPS=True)
    def test_enforced_a_member_of_a_qualifying_group_signs_in(self):
        self.qualifying("Physics")
        user, _ = self.attempt("jdoe")
        assert user is not None and user.email == "jdoe@example.com"

    @override_settings(WIA_ENFORCE_QUALIFYING_GROUPS=True)
    def test_enforced_with_no_qualifying_groups_everyone_signs_in(self):
        user, _ = self.attempt("jdoe")
        assert user is not None

    @override_settings(WIA_ENFORCE_QUALIFYING_GROUPS=True)
    def test_enforced_a_failed_lookup_refuses_a_returning_user(self):
        User.objects.create(username="jdoe")
        user, _ = self.attempt("jdoe", server_down=True)
        assert user is None, "membership could not be checked, yet the user was signed in"

    # --- what happens when the lookup fails, asserted as found --------------

    def test_a_failed_lookup_refuses_the_first_sign_in_and_leaves_no_account(self):
        user, _ = self.attempt("jdoe", server_down=True)

        assert user is None, "a failed directory lookup still signed the user in"
        assert not User.objects.filter(username="jdoe").exists(), "the refused sign-in left an account behind"

    def test_a_refused_first_sign_in_stays_refused_until_the_directory_answers(self):
        """Before c#47's F5 fix the second attempt found the leftover row and signed it in, with no profile or groups."""
        self.attempt("jdoe", server_down=True)
        user, _ = self.attempt("jdoe", server_down=True)
        assert user is None, "the second attempt signed in an account the directory never confirmed"

        user, _ = self.attempt("jdoe")
        assert user is not None and user.email == "jdoe@example.com"

    def test_a_failed_lookup_still_gives_a_returning_user_the_default_groups(self):
        default = Group.objects.create(name="Everyone")
        DefaultGroup.objects.create(group=default)
        User.objects.create(username="jdoe")

        user, _ = self.attempt("jdoe", server_down=True)

        assert user is not None, "a returning user was refused with qualifying groups off"
        assert list(user.groups.all()) == [default]

    # --- the lookup's connection ---------------------------------------------

    def test_the_lookup_has_a_timeout(self):
        _, directory = self.attempt("jdoe")
        options = dict(directory.connection.options)
        assert options.get(ldap.OPT_NETWORK_TIMEOUT) == 10 and options.get(ldap.OPT_TIMEOUT) == 10

    def test_the_timeout_is_a_setting(self):
        with override_settings(AD_LDAP_TIMEOUT=3):
            _, directory = self.attempt("jdoe")
        assert dict(directory.connection.options).get(ldap.OPT_NETWORK_TIMEOUT) == 3

    def test_the_lookup_uses_the_ca_certificate(self):
        with override_settings(AD_CERT_FILE="/etc/ssl/ad-ca.pem"):
            _, directory = self.attempt("jdoe")
        assert (ldap.OPT_X_TLS_CACERTFILE, "/etc/ssl/ad-ca.pem") in directory.module_options

    def test_a_failed_search_still_unbinds(self):
        """The service account binds, but jdoe isn't in the directory, so the search finds nothing."""
        user, directory = self.attempt("jdoe", users=[self.service])
        assert user is None
        assert directory.connection.unbound, "a failed lookup left the service-account connection open"

    # --- which memberOf names count -------------------------------------------

    def test_a_groups_container_is_not_a_group(self):
        with override_settings(AD_MIRROR_GROUPS=True):
            user, _ = self.attempt("jdoe")

        assert {g.name for g in user.groups.all()} == {"Physics"}, "the CN=Users container became a group"

    def test_a_missing_service_account_is_the_same_shape(self):
        """A wrong AD_LDAP_USER or AD_LDAP_PW fails the bind, not the search."""
        user, directory = self.attempt("jdoe", users=[self.jdoe])

        assert user is None
        assert directory.connection.binds, "the bind was never attempted"
        assert directory.connection.searches == [], "it searched after a failed bind"

    # --- the trivial guards -------------------------------------------------

    def test_no_username_is_refused_without_touching_the_directory(self):
        for empty in (None, ""):
            with self.subTest(username=empty):
                user, directory = self.attempt(empty)
                assert user is None
                assert directory.initialize_calls == []
                assert not User.objects.filter(username__in=(empty, "")).exists()

    @override_settings(AD_CLEAN_USERNAME_STRING="EXAMPLE\\")
    def test_the_username_is_cleaned_before_it_becomes_an_account(self):
        """IIS hands over DOMAIN\\user; the account should not be called that."""
        user, directory = self.attempt("EXAMPLE\\jdoe")

        assert user is not None and user.username == "jdoe", (
            "the domain prefix reached the Django username"
        )
        _base, _scope, filterstr, _attrs = directory.connection.searches[0]
        assert filterstr.endswith("=jdoe"), "the directory was searched for the uncleaned name"


_MIDDLEWARE = list(django_settings.MIDDLEWARE)
_MIDDLEWARE.insert(
    _MIDDLEWARE.index("django.contrib.auth.middleware.AuthenticationMiddleware") + 1,
    "django.contrib.auth.middleware.RemoteUserMiddleware",
)


@override_settings(
    AD_NT4_DOMAIN="EXAMPLE",
    AD_SEARCH_DN="DC=example,DC=com",
    AD_LDAP_URL="ldap://ad.example.com:389",
    AD_LDAP_USER="qatrack-service",
    AD_LDAP_PW="service-account-value",
    AD_CERT_FILE="",
    AD_CLEAN_USERNAME=None,
    AD_CLEAN_USERNAME_STRING="",
    CLEAN_USERNAME_STRING="",
    AUTHENTICATION_BACKENDS=["qatrack.accounts.backends.WindowsIntegratedAuthenticationBackend"],
    MIDDLEWARE=_MIDDLEWARE,
)
class TestWindowsIntegratedAuthenticationThroughTheMiddleware(TestCase):
    """The backend as a site uses it: behind Django's ``RemoteUserMiddleware``.

    The middleware calls ``authenticate(request, remote_user=...)``, and Django
    silently skips a backend whose signature does not take that keyword.
    """

    def setUp(self):
        self.directory = FakeDirectory(
            [
                FakeUser("jdoe", "irrelevant", email="jdoe@example.com", surname="Doe", given_name="Jane"),
                FakeUser("qatrack-service", "service-account-value"),
            ],
            settings=django_settings,
        )

    def test_the_web_servers_user_is_signed_in_with_a_directory_profile(self):
        with self.directory.patch():
            response = self.client.get("/", REMOTE_USER="jdoe")

        user = response.wsgi_request.user
        assert user.is_authenticated and user.username == "jdoe", "the middleware did not sign jdoe in"
        assert user.email == "jdoe@example.com"

    def test_the_signed_in_user_has_their_groups(self):
        default = Group.objects.create(name="Everyone")
        DefaultGroup.objects.create(group=default)
        with self.directory.patch():
            response = self.client.get("/", REMOTE_USER="jdoe")

        assert list(response.wsgi_request.user.groups.all()) == [default]

    def test_the_next_request_stays_signed_in_without_a_lookup(self):
        with self.directory.patch():
            self.client.get("/", REMOTE_USER="jdoe")
            lookups = len(self.directory.initialize_calls)
            response = self.client.get("/", REMOTE_USER="jdoe")

        assert response.wsgi_request.user.username == "jdoe"
        assert len(self.directory.initialize_calls) == lookups, "a returning user was looked up again"

    def test_a_deactivated_user_is_not_signed_in(self):
        User.objects.create(username="jdoe", is_active=False)
        with self.directory.patch():
            response = self.client.get("/", REMOTE_USER="jdoe")

        assert not response.wsgi_request.user.is_authenticated, "a deactivated account was signed in"

    def test_a_username_and_password_do_not_reach_the_trusted_backend(self):
        """The sign-in form's credentials must not be taken on trust."""
        from django.contrib.auth import authenticate

        with self.directory.patch():
            user = authenticate(None, username="jdoe", password="anything")

        assert user is None
        assert not User.objects.filter(username="jdoe").exists()


class TestMemberOfNames:

    def test_only_each_groups_own_name(self):
        values = [b"CN=Physics,CN=Users,DC=example,DC=com", b"CN=Therapy,OU=Groups,CN=Builtin,DC=example,DC=com"]
        assert backends._member_of_names(values) == {"Physics", "Therapy"}

    def test_an_escaped_comma_stays_in_the_name(self):
        assert backends._member_of_names([b"CN=Physics\\, Medical,OU=Groups,DC=example,DC=com"]) == {"Physics, Medical"}

    def test_empty_and_malformed_values_give_nothing(self):
        assert backends._member_of_names([b"", "", b"not a dn"]) == set()
