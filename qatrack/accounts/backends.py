try:
    import ldap
    import ldap.dn
    import ldap.filter
except ImportError:
    pass

import logging

from django.conf import settings
from django.contrib.auth.backends import ModelBackend
from django.contrib.auth.models import Group, User
from django.core.exceptions import PermissionDenied
from django_auth_adfs.backend import AdfsAuthCodeBackend

from qatrack.accounts.models import ActiveDirectoryGroupMap, DefaultGroup


class QATrackAccountBackend(ModelBackend):

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.logger = logging.getLogger('auth.QATrackAccountBackend')

    def authenticate(self, request, username=None, password=None):
        self.logger.info("Attempting to authenticate %s" % username)
        username = self.clean_username(username)
        self.logger.info("Cleaned username: %s" % username)

        user = super().authenticate(request, username=username, password=password)
        if user:
            self.logger.info("Successfully authenticated user: %s" % username)
            self.update_user_groups(user)
        else:
            self.logger.info("Authentication failed for user: %s" % username)

        return user

    def clean_username(self, username):
        """
        Performs any cleaning on the "username" prior to using it to get or
        create the user object.  Returns the cleaned username.

        By default, returns the username unchanged.
        """
        if settings.ACCOUNTS_CLEAN_USERNAME and callable(settings.ACCOUNTS_CLEAN_USERNAME):
            return settings.ACCOUNTS_CLEAN_USERNAME(username)
        return username.replace(settings.CLEAN_USERNAME_STRING, "")

    def update_user_groups(self, user):
        existing_user_groups = list(user.groups.all())
        default_groups = [dg.group for dg in DefaultGroup.objects.select_related("group")]
        for qat_group in default_groups:
            if qat_group not in existing_user_groups:
                self.logger.debug(f"User added to group '{qat_group.name}'")
                user.groups.add(qat_group)


# stripped down version of http://djangosnippets.org/snippets/901/
class ActiveDirectoryGroupMembershipSSLBackend:

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.logger = logging.getLogger('auth.ActiveDirectoryGroupMembershipSSLBackend')

        ldap.set_option(ldap.OPT_REFERRALS, 0)  # DO NOT TURN THIS OFF OR SEARCH WON'T WORK!
        if settings.AD_CERT_FILE:
            self.logger.debug("Setting TLS CERTFILE %s." % settings.AD_CERT_FILE)
            ldap.set_option(ldap.OPT_X_TLS_CACERTFILE, settings.AD_CERT_FILE)

    def authenticate(self, request, username=None, password=None):

        self.logger.info("Attempting to authenticate %s" % username)
        username = self.clean_username(username)
        self.logger.info("Cleaned username: %s" % username)

        try:
            if len(password) == 0:
                self.logger.info("Failed to authenticate user. No password provided.")
                return None

            self.logger.debug("Initializing with ldap url=%s" % settings.AD_LDAP_URL)
            l = ldap.initialize(settings.AD_LDAP_URL)
            l.set_option(ldap.OPT_PROTOCOL_VERSION, 3)

            binddn = "%s@%s" % (username, settings.AD_NT4_DOMAIN)
            self.logger.debug("Binding with binddn=%s" % binddn)
            l.simple_bind_s(binddn, password)

            user_attrs = self.get_user_attrs(l, username)
            qualified_groups = ActiveDirectoryGroupMap.qualified_ad_group_names()
            if qualified_groups:
                if len(set(qualified_groups) & set(user_attrs['member_of'])) == 0:
                    self.logger.info((
                        "successfully authenticated: %s but they don't belong to a qualified group. "
                        "Qualified Groups: %s AD member_of: %s"
                    ) % (username, ', '.join(qualified_groups), ', '.join(user_attrs['member_of'])))
                    return None

            self.logger.debug("successfully authenticated: %s" % username)

            return self.get_or_create_user(username, user_attrs)

        except ldap.INVALID_CREDENTIALS:
            self.logger.info("Invalid username or password for user: %s" % username)
            return None
        except ldap.SERVER_DOWN:
            self.logger.exception("Unable to contact LDAP server")
        except Exception:
            self.logger.exception("Exception occurred while trying to authenticate %s" % username)
            return None
        finally:
            try:
                l.unbind_s()
            except Exception:
                pass

    def get_user_attrs(self, con, username):

        self.logger.debug("Searching active directory for user attributes with search DN: %s" % settings.AD_SEARCH_DN)

        result = con.search_ext_s(
            settings.AD_SEARCH_DN,
            ldap.SCOPE_SUBTREE,
            "%s=%s" % (settings.AD_LU_ACCOUNT_NAME, ldap.filter.escape_filter_chars(username)),
            settings.AD_SEARCH_FIELDS,
        )[0][1]

        email = result.get(settings.AD_LU_MAIL, [""])[0]
        last_name = result.get(settings.AD_LU_SURNAME, [""])[0]
        first_name = result.get(settings.AD_LU_GIVEN_NAME, [""])[0]
        email = email.decode('utf-8') if isinstance(email, bytes) else email
        last_name = last_name.decode('utf-8') if isinstance(last_name, bytes) else last_name
        first_name = first_name.decode('utf-8') if isinstance(first_name, bytes) else first_name
        attrs = {
            'email': email,
            'last_name': last_name,
            'first_name': first_name,
        }

        attrs['member_of'] = _member_of_names(result.get(settings.AD_LU_MEMBER_OF, [""]))

        return attrs

    def get_or_create_user(self, username, user_attrs):

        try:
            self.logger.debug("Looking for existing user with username: %s" % username)
            user = User.objects.get(username=username)
            self.logger.debug("Found existing user with username: %s" % username)
        except User.DoesNotExist:
            self.logger.debug("No existing user with username: %s" % username)
            user = User(username=username, is_staff=False, is_superuser=False)
            user.set_unusable_password()
            try:
                user.save()
                self.logger.info("Created user with username: %s" % username)
            except Exception:
                self.logger.info("Creation of user failed")
                return None

        self.update_user_attributes(user, user_attrs)

        return user

    def update_user_attributes(self, user, user_attrs):

        self.logger.info("Updating user info for %s" % user.username)

        # get personal info
        user.email = user_attrs['email'] or user.email
        user.last_name = user_attrs['last_name'] or user.last_name
        user.first_name = user_attrs['first_name'] or user.first_name

        _add_directory_groups(user, user_attrs['member_of'], settings.AD_MIRROR_GROUPS, self.logger)

        user.save()

    def get_user(self, user_id):
        try:
            user = User.objects.get(pk=user_id)
        except User.DoesNotExist:
            return None
        # As ModelBackend does: deactivating an account ends its existing sessions.
        return user if user.is_active else None

    def clean_username(self, username):
        """
        Performs any cleaning on the "username" prior to using it to get or
        create the user object.  Returns the cleaned username.

        By default, returns the username unchanged.
        """
        if settings.AD_CLEAN_USERNAME and callable(settings.AD_CLEAN_USERNAME):
            return settings.AD_CLEAN_USERNAME(username)
        return username.replace(settings.CLEAN_USERNAME_STRING, "").replace(settings.AD_CLEAN_USERNAME_STRING, "")


def _decoded(value):
    """python-ldap returns bytes; anything else, `None` included, passes through."""
    if isinstance(value, bytes):
        return value.decode('utf-8', errors='replace')
    return value


def _member_of_names(values):
    """Each ``memberOf`` group's own name: ``CN=TestGroup,CN=Users,DC=...`` gives TestGroup, not its container."""
    names = set()
    for member_of in values:
        try:
            first_rdn = ldap.dn.str2dn(_decoded(member_of) or "")[0]
        except (ldap.DECODING_ERROR, IndexError):
            continue
        names.update(value for attr, value, _flags in first_rdn if attr.lower() == "cn" and value)
    return names


def _add_directory_groups(user, ad_group_names, mirror, logger):
    """Add the default groups, mapped groups and same-named groups (created when ``mirror``). Never removes one."""
    existing_user_groups = list(user.groups.all())

    default_groups = [dg.group for dg in DefaultGroup.objects.select_related("group")]
    for qat_group in default_groups:
        if qat_group not in existing_user_groups:
            logger.debug(f"User added to group '{qat_group.name}'")
            user.groups.add(qat_group)

    ad_group_map = ActiveDirectoryGroupMap.group_map()
    for ad_group_name in ad_group_names:

        qatrack_groups = ad_group_map.get(ad_group_name, [])

        try:
            if mirror and ad_group_name:
                group, _ = Group.objects.get_or_create(name=ad_group_name)
                logger.debug(f"Created group '{ad_group_name}'")
            else:
                group = Group.objects.get(name=ad_group_name)

            qatrack_groups.append(group)
        except Group.DoesNotExist:
            pass

        for qat_group in qatrack_groups:
            if qat_group not in existing_user_groups:
                logger.debug(f"User added to group '{qat_group.name}'")
                user.groups.add(qat_group)


class WindowsIntegratedAuthenticationBackend(ModelBackend):

    # Create a User object if not already in the database?
    create_unknown_user = True

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.logger = logging.getLogger('auth.WindowsIntegratedAuthenticationBackend')

    def authenticate(self, request, remote_user=None, username=None):
        """
        The username passed is considered trusted.  This
        method simply returns the ``User`` object with the given username,
        creating a new ``User`` object if ``create_unknown_user`` is ``True``.

        Returns None if ``create_unknown_user`` is ``False`` and a ``User``
        object with the given username is not found in the database.

        Django's ``RemoteUserMiddleware`` passes ``remote_user``; ``username``
        is still accepted for callers of its own.
        """
        username = remote_user or username
        if not username:
            return
        username = self.clean_username(username)

        # Note that this could be accomplished in one try-except clause, but
        # instead we use get_or_create when creating unknown users since it has
        # built-in safeguards for multiple threads.
        if self.create_unknown_user:
            user, created = User.objects.get_or_create(username=username)
            if created:
                configured = self.configure_user(user)
                if configured is None:
                    # Leave no account behind, or the next request would sign it in as a returning user.
                    user.delete()
                return configured
        else:
            try:
                user = User.objects.get(username=username)
            except User.DoesNotExist:
                return None
        if not self.user_can_authenticate(user):
            self.logger.warning("Windows sign-in refused for %s: the account is deactivated" % user.username)
            return None
        return self.update_user(user)

    def lookup(self, username):
        """The user's directory entry, read with the service account (AD_LDAP_USER). Raises when it can't."""
        ldap.set_option(ldap.OPT_REFERRALS, 0)  # DO NOT TURN THIS OFF OR SEARCH WON'T WORK!
        if settings.AD_CERT_FILE:
            ldap.set_option(ldap.OPT_X_TLS_CACERTFILE, settings.AD_CERT_FILE)
        l = ldap.initialize(settings.AD_LDAP_URL)
        try:
            timeout = getattr(settings, "AD_LDAP_TIMEOUT", 10)
            l.set_option(ldap.OPT_PROTOCOL_VERSION, 3)
            l.set_option(ldap.OPT_NETWORK_TIMEOUT, timeout)
            l.set_option(ldap.OPT_TIMEOUT, timeout)
            binddn = "%s@%s" % (settings.AD_LDAP_USER, settings.AD_NT4_DOMAIN)
            l.bind_s(binddn, settings.AD_LDAP_PW)
            return l.search_ext_s(
                settings.AD_SEARCH_DN,
                ldap.SCOPE_SUBTREE,
                "%s=%s" % (settings.AD_LU_ACCOUNT_NAME, ldap.filter.escape_filter_chars(username)),
                settings.AD_SEARCH_FIELDS,
            )[0][1]
        finally:
            try:
                l.unbind_s()
            except Exception:
                pass

    def qualifies(self, username, result):
        """False when WIA_ENFORCE_QUALIFYING_GROUPS is on, qualifying groups exist, and the entry is in none of them."""
        if not getattr(settings, "WIA_ENFORCE_QUALIFYING_GROUPS", False):
            return True
        qualified_groups = ActiveDirectoryGroupMap.qualified_ad_group_names()
        if not qualified_groups:
            return True
        member_of = _member_of_names(result.get(settings.AD_LU_MEMBER_OF, [b""]))
        if set(qualified_groups) & member_of:
            return True
        self.logger.warning(
            "Windows sign-in refused for %s: not in a qualifying group (%s)" % (username, ", ".join(qualified_groups))
        )
        return False

    def apply_directory_entry(self, user, result, keep_existing):
        """Name, email and groups from a directory entry, as the Active Directory backend does at each sign-in.

        Values are decoded, or Django saves the text "b'...'". A missing attribute is "" (the columns are NOT NULL);
        with ``keep_existing`` an empty one leaves what the account already has.
        """
        for field, attr in (("email", settings.AD_LU_MAIL), ("last_name", settings.AD_LU_SURNAME),
                            ("first_name", settings.AD_LU_GIVEN_NAME)):
            value = _decoded(result.get(attr, [b""])[0]) or ""
            if value or not keep_existing:
                setattr(user, field, value)
        user.save()
        _add_directory_groups(
            user, _member_of_names(result.get(settings.AD_LU_MEMBER_OF, [b""])), settings.AD_MIRROR_GROUPS, self.logger,
        )

    def update_user(self, user):
        """A returning user: refresh name, email and groups, and return the user, or None if refused.

        A failed lookup still signs them in, unchanged, unless WIA_ENFORCE_QUALIFYING_GROUPS is on.
        """
        try:
            result = self.lookup(user.username)
        except Exception:
            if getattr(settings, "WIA_ENFORCE_QUALIFYING_GROUPS", False):
                self.logger.exception("Directory lookup failed for %s; refused (qualifying groups enforced)" % user.username)
                return None
            self.logger.exception("Directory lookup failed for %s; signing in without updating" % user.username)
            # The default groups need no directory, so a returning user still gets them.
            _add_directory_groups(user, set(), False, self.logger)
            return user
        if not self.qualifies(user.username, result):
            return None
        self.apply_directory_entry(user, result, keep_existing=True)
        return user

    def clean_username(self, username):
        """
        Performs any cleaning on the "username" prior to using it to get or
        create the user object.  Returns the cleaned username.

        By default, returns the username unchanged.
        """
        if settings.AD_CLEAN_USERNAME and callable(settings.AD_CLEAN_USERNAME):
            return settings.AD_CLEAN_USERNAME(username)
        return username.replace(settings.CLEAN_USERNAME_STRING, "").replace(settings.AD_CLEAN_USERNAME_STRING, "")

    def configure_user(self, user):
        """A new user: name, email and groups from the directory, unprivileged, with no local password.

        A failed lookup returns None, refusing this first sign-in (the account row is kept).
        """
        user.is_staff = False
        user.is_superuser = False
        user.set_unusable_password()
        try:
            result = self.lookup(user.username)
        except Exception:
            self.logger.exception("Directory lookup failed for new user %s" % user.username)
            return None
        if not self.qualifies(user.username, result):
            return None
        self.apply_directory_entry(user, result, keep_existing=False)
        return user


def _adfs_group_names(groups):
    """A list of AD FS / Entra group names.

    django-auth-adfs passes a list. A claims dict (older callers, and the
    unit tests) is read for ``GROUPS_CLAIM``. One group sent as a string is
    one group, not a set of its letters.
    """
    from django_auth_adfs.config import settings as adfs_settings

    if isinstance(groups, dict):
        groups = groups.get(adfs_settings.GROUPS_CLAIM, [])
    if groups is None:
        return []
    if isinstance(groups, str):
        return [groups]
    return list(groups)


class QATrackAdfsAuthCodeBackend(AdfsAuthCodeBackend):
    """Note https://github.com/jobec/django-auth-adfs/issues/31#issuecomment-384034365
    was extremely helpful in getting an Windows Server 2016 ADFS test server set up!"""

    def authenticate(self, request=None, authorization_code=None, **kwargs):
        try:
            return super().authenticate(request=request, authorization_code=authorization_code, **kwargs)
        except PermissionDenied:
            return None

    def create_user(self, claims):

        from django_auth_adfs.backend import logger
        from django_auth_adfs.config import settings as adfs_settings

        username = claims[adfs_settings.USERNAME_CLAIM]

        qualified_groups = ActiveDirectoryGroupMap.qualified_ad_group_names()
        if qualified_groups and adfs_settings.GROUPS_CLAIM:
            # The groups the library worked out just before calling us (see
            # process_user_groups), else the token's own claim.
            claim_groups = self.__dict__.pop('_claim_groups', None)
            if claim_groups is None:
                claim_groups = _adfs_group_names(claims)
            if len(set(qualified_groups) & set(claim_groups)) == 0:
                logger.info(
                    "successfully authenticated: %s but they don't belong to a qualifying group (%s)" %
                    (username, ', '.join(qualified_groups))
                )
                raise PermissionDenied

        username = self.clean_username(username)
        claims[adfs_settings.USERNAME_CLAIM] = username

        return super().create_user(claims)

    def clean_username(self, username):
        """
        Performs any cleaning on the "username" prior to using it to get or
        create the user object.  Returns the cleaned username.

        By default, returns the username unchanged.
        """
        if settings.ACCOUNTS_CLEAN_USERNAME and callable(settings.ACCOUNTS_CLEAN_USERNAME):
            return settings.ACCOUNTS_CLEAN_USERNAME(username)
        return username.replace(settings.CLEAN_USERNAME_STRING, "")

    def process_user_groups(self, claims, access_token):
        """Keep the groups the library worked out, so ``create_user`` can check them.

        django-auth-adfs calls this before ``create_user``. It returns the
        user's groups as a list, taken from the token, or from Microsoft Graph
        when Entra ID leaves them out of a token (a user in many groups).
        """
        groups = super().process_user_groups(claims, access_token)
        self._claim_groups = groups
        return groups

    def update_user_groups(self, user, claim_groups):
        """
        AdfsAuthCodeBackend syncs Django groups and AD FS groups by default.
        That is to say it will remove a user from a group if the group is not
        present in the claims.  Since we rely so heavily on Django group based
        permissions and may be adapting existing QATrack+ installations to use
        AD FS, we will not remove users from groups when using this backend.
        If you want to use the default behaviour (that is always sync groups)
        then you can use the django_adfs.backends.AdfsAuthCodeBackend.

        Args:
            user (django.contrib.auth.models.User): User model instance
            claim_groups (list): The user's group names, as django-auth-adfs
                passes them. A claims dict is also accepted, and read for
                ``GROUPS_CLAIM``.
        """

        from django_auth_adfs.backend import logger
        from django_auth_adfs.config import settings as adfs_settings

        if adfs_settings.GROUPS_CLAIM:

            claim_groups = _adfs_group_names(claim_groups) + [""]

            existing_user_groups = list(user.groups.all())

            default_groups = [dg.group for dg in DefaultGroup.objects.select_related("group")]
            for qat_group in default_groups:
                if qat_group not in existing_user_groups:
                    logger.debug(f"User added to group '{qat_group.name}'")
                    user.groups.add(qat_group)

            ad_group_map = ActiveDirectoryGroupMap.group_map()
            for ad_group_name in claim_groups:

                qatrack_groups = ad_group_map.get(ad_group_name, [])

                try:
                    if adfs_settings.MIRROR_GROUPS and ad_group_name:
                        group, _ = Group.objects.get_or_create(name=ad_group_name)
                        logger.debug(f"Created group '{ad_group_name}'")
                    else:
                        group = Group.objects.get(name=ad_group_name)

                    qatrack_groups.append(group)
                except Group.DoesNotExist:
                    pass

                for qat_group in qatrack_groups:
                    if qat_group not in existing_user_groups:
                        logger.debug(f"User added to group '{qat_group.name}'")
                        user.groups.add(qat_group)
