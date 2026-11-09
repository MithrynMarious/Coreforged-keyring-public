"""One shape for every tool failure, and the boundary that sends it.

A tool reports a failure it knows about by returning ``tool_error(...)``, a plain dict:

    error          the sentence for the reader, worded as the tool already words it
    errorCategory  transient, validation, business, permission or internal
    isRetryable    whether the same call may simply be made again
    tried          what was done here before giving up, only when something was
    partial        the part of the work that finished, only when some of it did

with any other detail the tool sends beside its sentence. Code that calls a tool's function directly
still gets that dict.

``flag_failures(fn)`` wraps a tool's function where the tool is registered. A failure then reaches the
client with MCP's isError set, carrying the body twice: as structured content and as JSON text. A
success passes through untouched. An exception becomes the internal shape, which names the tool and
the exception's type and nothing else. The exception's own text can hold a value the tool was given,
so it goes to the server's stderr with the traceback, never into the answer.

The category tells an agent what to do next: try again (transient), change the call (validation),
explain the rule to the person it works for (business), ask for access (permission), or report the
fault (internal).
"""
from __future__ import annotations

import bisect
import functools
from contextlib import nullcontext
import inspect
import json
import re
import sys
import traceback
import unicodedata
from typing import Any, Callable

from mcp.types import CallToolResult, TextContent

CATEGORIES = ("transient", "validation", "business", "permission", "internal")

# The internal shape's sentence. DRAFT wording, waiting for approval.
INTERNAL_SENTENCE = ("DRAFT: {tool} stopped on an unexpected fault inside CoreForged ({fault}). It may not "
                     "have finished its work. The details went to the server's log, not into this answer.")

_OWN_KEYS = frozenset({"error", "errorCategory", "isRetryable", "tried", "partial"})

# A detail key made of one of these words would hold a credential, a request's contents, a program's
# output or a stack trace, so the helper refuses it, at any depth of the detail. A key that ends in a
# label word names a thing without holding it ("secret_name"), so it stays; an id is no label. The
# keys of ``partial`` are results, so they aren't checked.
_REFUSED_WORDS = frozenset({
    "secret", "password", "passwd", "passphrase", "passcode", "pwd", "otp", "token", "jwt", "session",
    "authorization", "auth", "bearer", "cookie", "cookies", "credential", "credentials", "apikey", "key",
    "signature", "dsn", "params", "parameters", "arguments", "args", "argv", "kwargs", "command", "cmd", "env",
    "url", "query", "headers", "header", "body", "payload", "response", "output", "stdout", "stderr",
    "exception", "traceback", "stack", "stacktrace",
})
_REFUSED_PHRASES = (("connection", "string"), ("private", "pem"))
_LABEL_WORDS = frozenset({"name", "names", "kind", "type", "count"})
# What names a key in a child's own content (_names_a_key): the helper's words and these, each also with a trailing
# "s", and these phrases. A word is matched whole, never searched for inside a name, so "monkey" stays readable.
_KEY_WORDS = _REFUSED_WORDS | frozenset({
    "cred", "privkey", "keyfile", "accesstoken", "authtoken", "privatekey", "sessionid", "connectionstring", "pin",
    "pword", "totp", "license", "pw",
})
_KEY_PHRASES = _REFUSED_PHRASES + (("pass", "word"),)
# A word glued onto one of these reads as a key too, as dbtoken, masterkey, dbpass and dbpw do, but none of _NOT_JOINED.
_JOINED_ENDS = ("password", "passwd", "secret", "token", "key", "pass", "pw")
_NOT_JOINED = frozenset({
    "monkey", "donkey", "turkey", "hockey", "jockey", "whiskey", "lackey", "flunkey", "malarkey", "hotkey", "turnkey",
    "latchkey", "compass", "encompass", "bypass", "surpass", "trespass", "overpass", "underpass", "lowpass",
    "highpass", "bandpass", "allpass", "multipass", "renderpass", "subpass", "betoken",
})
# The words of _KEY_WORDS that name a credential, for the flag rule and a said line's member, header and NAME=VALUE:
# a flag cuts the word after it only when it names one of these, so --output, --url and --env show their values, and
# "url": or env= keeps its value in a said line.
_CREDENTIAL_WORDS = frozenset({
    "secret", "password", "passwd", "passphrase", "passcode", "pwd", "otp", "token", "jwt", "session",
    "authorization", "auth", "bearer", "cookie", "cookies", "credential", "credentials", "apikey", "key", "signature",
    "dsn", "cred", "privkey", "keyfile", "accesstoken", "authtoken", "privatekey", "sessionid", "connectionstring",
    "pin", "pword", "totp", "license", "pw",
})
_CREDENTIAL_FLAG_WORDS = _CREDENTIAL_WORDS | frozenset({"pass", "pw", "passin", "passout"})  # as -passin pass:<key>
_PATH_ENDINGS = ("file", "path", "dir")  # a flag whose name ends so takes a path, not a key, as --key-file does
# On a line that also says --type SecureString, as aws ssm put-parameter does for a secret, --value is a credential
# flag too, so its word is cut. So is the word given as Value on a line that gives SecureString as its Type, as
# boto3's put_parameter(Value=..., Type='SecureString') and its JSON do, in either order. On any other line --value
# and Value keep their word.
_SECURE_STRING = re.compile(r'(?i)(?<![\w-])(?:--type(?:=|\s+|["\']\s*,\s*["\'])["\']?'
                            r'|\\{0,8}["\']?type\\{0,8}["\']?[ \t]*[:=][ \t]*\\{0,8}["\']?)securestring(?![\w-])')
# A count of tokens, as max_tokens is: only these words before "tokens", and only for a number.
_COUNT_WORDS = frozenset({"max", "input", "output", "total", "prompt", "completion"})
# These count only before the plural "tokens", as in cache_read_input_tokens, so read_token is no count.
_PLURAL_COUNT_WORDS = _COUNT_WORDS | frozenset({"cache", "cached", "read", "creation", "reasoning", "audio",
                                                "accepted", "rejected", "prediction"})
# A word of status, never a key, as in "token: invalid".
_STATUS_WORDS = (r"invalid|expired|missing|required|revoked|malformed|empty|none|null|unset|undefined|rejected|denied|"
                 r"unauthorized|forbidden|incorrect|wrong|absent|redacted|hidden|masked")
_STATUS = re.compile("(?i)" + _STATUS_WORDS)
_NUMBER = re.compile(r"-?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?")
_KEY_RUN = re.compile(r"[A-Za-z0-9]{16,}")  # a run as long as the scanner's shortest key-like value
_PROBE = "Probe0123456789Probe0123"  # a key-like value that each name-then-value shape takes, and no other shape

# Key shapes, after the pre-push scanner's list. What the boundary logs has each match cut out. A fixed prefix has no
# word boundary on its left, and ghp_, AKIA and npm_ none on their right, so a key glued to a word is cut too:
# cutting a log too much costs nothing. sk- and re_, which many words hold, are cut unless a lower-case letter
# comes first.
_SCANNER_SHAPES = [re.compile(shape) for shape in (
    r"sk-ant-[A-Za-z0-9_-]{20,}",
    r"(?<![a-z])sk-(?!ant-)(?:proj-)?[A-Za-z0-9_-]{32,}",
    r"AKIA[0-9A-Z]{16}",
    r"(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{50,}",
    r"xox[baprs]-[A-Za-z0-9-]{10,}",
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)",
    r"AIza[0-9A-Za-z_-]{35}",
    r"GOCSPX-[A-Za-z0-9_-]{28}",
    r"(?:sk|rk)_live_[0-9A-Za-z]{24,}|whsec_[A-Za-z0-9]{24,}",
    r"(?<![a-z])re_[A-Za-z0-9_]{20,}",
    r"pypi-AgEIcHlwaS5vcmc[A-Za-z0-9_-]{50,}",
    r"npm_[A-Za-z0-9]{36}",
    r"eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}",
    r"\b[0-9]{8,10}:AA[A-Za-z0-9_-]{33}\b",
    r"sb_secret_[A-Za-z0-9_-]{20,}",
    r"1//0[A-Za-z0-9_-]{30,}",
    r"(?i)developer[_-]token[\"']?\s*[:=]\s*[\"']?(?P<value>[A-Za-z0-9_-]{20,40})(?![A-Za-z0-9_-])",
    r"(?i)(?:password|passwd|pwd)[\"']?\s*[:=]\s*(?P<q>[\"'])(?P<value>(?:(?!(?P=q))\S){8,})(?P=q)",
    r"(?i)\bbearer\s+(?P<value>[A-Za-z0-9._~+/=-]{16,})",
    r"(?i)secret(?P<gap>(?:(?!secret).){0,200}?[:=|][\s\"'`*]*)(?P<value>[0-9a-f]{32,})(?![0-9a-z])",
    r"(?m)^[\s\"'`*|]*(?P<value>[0-9a-fA-F]{32,})[\s\"'`*|,;]*$",
    # Beyond the scanner's list: the word secret, a separator and any key-like value of 16 or more.
    r"(?i)secret(?P<gap>(?:(?!secret).){0,200}?[:=|][\s\"'`*]*)(?P<value>[A-Za-z0-9_+/=.~-]{16,})",
    # Beyond the scanner's list too: a URL's or a DSN's password, before the @. It starts at the "://" after a scheme's
    # last character, so no start reads a run of scheme characters, and a scheme of any length is read.
    # PHP's JSON writes each "/" as "\/", so either is read. The password may hold "@": it ends at the "@" that a host
    # with no "@" of its own follows.
    r'(?<=[A-Za-z0-9+.-]):\\?/\\?/[^\s/:@]*:(?P<value>[^\s/]+?)@(?=[^\s/@]*(?:[/?#\s]|$))',
)]
# A header's "Name: value". The name may be quoted, and INI writes "name : value", so spaces may come before the colon.
# A scheme may come before the value, as in "Basic <value>"; under an authorization name (RFC 7235), any one word of
# letters and dashes is the scheme, as Splunk, Client-ID and DeepL-Auth-Key are, with a known scheme before it at most,
# as in "Bearer Token <value>", and the value may then be quoted. Under any other name a word is the value, so a password
# of plain letters before a status word is still cut. YAML's anchors and tags (&k, !!str) may come before the value too,
# and a block scalar's indicator (|, >-) puts the value on the next line. A value may not be a scheme word with more
# after it, unless that is a word of status, so a key after the scheme and a colon is left for the second pass.
_SCHEMES = r"(?i:basic|bearer|token|digest|negotiate|ntlm|apikey|api-key|key|jwt|bot|ssws)"
_ANY_SCHEME = r"[A-Za-z][A-Za-z-]{0,30}"
_HEADER_NAME = (r'(?<![A-Za-z0-9_.-])(?P<hq>["\']?)(?P<name>(?P<auth>(?i:[A-Za-z0-9_-]{0,50}authorization))|'
                r'(?!(?i:[A-Za-z0-9_-]{0,50}authorization)(?P=hq)[ \t]*:)[A-Za-z_][A-Za-z0-9_.-]{0,60})(?P=hq)[ \t]*:[ \t]*')
# Under any other credential name, a word is a scheme only when a key-like run of 16 or more follows it, as Splunk does
# in X-Api-Key: Splunk <value>, and a block scalar's indicator may carry a comment.
# What follows a scheme's word under any other name: a key-like run, sixteen being enough to say so, or a key cut.
_KEYLIKE_NEXT = r'(?:["\']?[A-Za-z0-9+/=_.~-]{16}|\[cut\])'
_NOT_STATUS_NEXT = r'[ \t]+(?!(?i:' + _STATUS_WORDS + r')\b)\S'
_HEADER_BEFORE = (r'(?:(?P<sch>' + _SCHEMES + r')[ \t]+)?'
                  r'(?:(?P<any>' + _ANY_SCHEME + r')[ \t]+(?(auth)|(?=' + _KEYLIKE_NEXT + r')))?'
                  r'(?:(?P<tag>(?:(?:&[A-Za-z0-9_-]+|![A-Za-z0-9_!:-]*)[ \t]+)+))?'
                  r'(?:(?P<block>[|>][-+0-9]{0,2}[ \t]*(?:#[^\n]{0,200})?\n[ \t]*))?'
                  r'(?!(?(auth)' + _ANY_SCHEME + _NOT_STATUS_NEXT + r'|(?:' + _SCHEMES + _NOT_STATUS_NEXT + r'|'
                  + _ANY_SCHEME + r'[ \t]+' + _KEYLIKE_NEXT + r')))')
_QUOTED_VALUE = r'(?:"[^"\n]{1,400}"|\'[^\'\n]{1,400}\')'  # only after a scheme, an anchor or a tag
_HEADER_VALUE = (r'<[^<>\n]{0,200}>|(?(block)[^\n]+|(?!))|(?(sch)' + _QUOTED_VALUE + r'|(?(any)' + _QUOTED_VALUE
                 + r'|(?(tag)' + _QUOTED_VALUE + r'|(?!))))|')
# Key shapes that name the key beside them (_spared_by_name), never cut for a stand-in, a word of status or a count of
# tokens. The value field beside a name field and a pair in JSON text cut when the name names a key (_holds_key_name).
# A JSON member, in double quotes, in single quotes as Python writes one, or escaped once or more inside another JSON
# string, .NET's <add key="Name" value="..."/>, NAME=VALUE, quoted or bare, with "=" or, quoted, ":" and spaces as YAML,
# TOML and INI lines have them, TOML's triple-quoted value, the header's "Name: value" above, and an XML element's text,
# cut when the name names a credential (_credential_name). The word after a flag, quoted or bare, after a space, "=" or
# ":" or in a quoted list, cuts when the flag names one (_credential_flag).
_NAMED_SHAPES = [re.compile(shape) for shape in (
    (r'(?i)"(?:name|key|[a-z]*name)"\s*:\s*"(?P<name>(?:[^"\\]|\\.){1,200})"\s*,\s*'
     r'"(?:value|data|val|content|[a-z]*value)"\s*:\s*"(?P<value>(?:[^"\\]|\\.)*)"'),
    r'\[\s*"(?P<name>(?:[^"\\]|\\.){1,200})"\s*,\s*"(?P<value>(?:[^"\\]|\\.)*)"\s*\]',
    r'"(?P<name>(?:[^"\\]|\\.){1,200})"\s*:\s*"(?P<value>(?:[^"\\]|\\.)*)"',
    r"'(?P<name>(?:[^'\\]|\\.){1,200})'\s*:\s*'(?P<value>(?:[^'\\]|\\.)*)'",
    (r'(?i)\b(?:key|name)[ \t]*=[ \t]*(?P<aq>["\'])(?P<name>(?:(?!(?P=aq))[^\n]){1,200})(?P=aq)[^<>\n]{0,200}?'
     r'\bvalue[ \t]*=[ \t]*(?P<vq>["\'])(?P<value>(?:(?!(?P=vq))[^\n])*)(?P=vq)'),
    # The same <add> with value= before key=, read before NAME=VALUE would cut the key's name.
    (r'(?i)\bvalue[ \t]*=[ \t]*(?P<vq>["\'])(?P<value>(?:(?!(?P=vq))[^\n])*)(?P=vq)[^<>\n]{0,200}?'
     r'\b(?:key|name)[ \t]*=[ \t]*(?P<aq>["\'])(?P<name>(?:(?!(?P=aq))[^\n]){1,200})(?P=aq)'),
    # The same two <add> shapes with the gap free to cross a newline, as when value="..." comes on the line after
    # <add key="Name", or each attribute sits on its own line. Their gap holds no other key=, name= or value= of the
    # kind it starts from, so an attribute before the pair can't take the pair in. They are read before NAME=VALUE for
    # the same reason: that cuts the name, and a pair whose name is cut can't be told from one whose name is harmless.
    (r'(?i)\b(?:key|name)[ \t]*=[ \t]*(?P<aq>["\'])(?P<name>(?:(?!(?P=aq))[^\n]){1,200})(?P=aq)'
     r'(?:(?!\b(?:key|name)[ \t]*=)[^<>]){0,200}?'
     r'\bvalue[ \t]*=[ \t]*(?P<vq>["\'])(?P<value>(?:(?!(?P=vq))[^\n])*)(?P=vq)'),
    (r'(?i)\bvalue[ \t]*=[ \t]*(?P<vq>["\'])(?P<value>(?:(?!(?P=vq))[^\n])*)(?P=vq)'
     r'(?:(?!\bvalue[ \t]*=)[^<>]){0,200}?'
     r'\b(?:key|name)[ \t]*=[ \t]*(?P<aq>["\'])(?P<name>(?:(?!(?P=aq))[^\n]){1,200})(?P=aq)'),
    (r'(?<![A-Za-z0-9_./-])(?P<name>[A-Za-z_][A-Za-z0-9_.-]{0,80})[ \t]*[=:][ \t]*\\?(?P<q>["\'])'
     r'(?P<value>(?:(?!\\?(?P=q))[^\n])+)\\?(?P=q)'),
    (r'(?<![A-Za-z0-9_./-])(?P<name>[A-Za-z_][A-Za-z0-9_.-]{0,80})[ \t]*=(?!=)[ \t]*(?!\\?["\'])'
     r'(?P<value>[^\s&;,"\'<>]+)'),
    (_HEADER_NAME + _HEADER_BEFORE
     + r'(?!["\']?[A-Za-z_][A-Za-z0-9_.-]{0,60}["\']?:(?:\s|$))'
     + r'(?P<value>' + _HEADER_VALUE + r'[^\s,;"\'<>}]+)'),
    (r'(?<![\w-])--?(?P<flag>[A-Za-z][A-Za-z0-9_.-]{0,60})(?:(?P<sq>\')\s*,\s*\'|"\s*,\s*"|[=:]|\s+)'
     r'(?P<value>(?!\\?["\'])(?!-)(?:<[^<>\n]{0,200}>|(?(sq)[^\s\',\]]+|[^\s",\]]+)))'),
    (r'(?<![\w-])--?(?P<flag>[A-Za-z][A-Za-z0-9_.-]{0,60})(?:[=:]|\s+)\\?(?P<q>["\'])'
     r'(?P<value>(?:(?!\\?(?P=q))[^\n])+)\\?(?P=q)'),
    (r'(?<!\\)(?P<bs>\\{1,16})"(?P<name>(?:[^"\\]|\\+[^"\\]|(?!(?P=bs)")\\+"){1,200}?)(?P=bs)"\s*:\s*(?P=bs)"'
     r'(?P<value>(?:[^"\\]|\\+[^"\\]|(?!(?P=bs)")\\+")*?)(?P=bs)"'),
    (r'(?<![A-Za-z0-9_./-])(?P<name>[A-Za-z_][A-Za-z0-9_.-]{0,80})[ \t]*=[ \t]*(?P<q>"""|\'\'\')'
     r'(?P<value>(?:(?!(?P=q))[\s\S]){1,400}?)(?P=q)'),
    r'<(?P<name>[A-Za-z_][A-Za-z0-9_.:-]{0,60})(?:\s[^<>\n]{0,200})?>(?P<value>[^<>\n]{1,400})</(?P=name)\s*>',
    # An element whose text is CDATA, as <password><![CDATA[...]]></password> is.
    (r'<(?P<name>[A-Za-z_][A-Za-z0-9_.:-]{0,60})(?:\s[^<>\n]{0,200})?><!\[CDATA\['
     r'(?P<value>(?:(?!\]\]>)[^\n]){1,400})\]\]></(?P=name)\s*>'),
)]
(_LABEL_SHAPE, _PAIR_SHAPE, _MEMBER_SHAPE, _SQ_MEMBER_SHAPE, _ATTR_SHAPE, _ATTR_REVERSED_SHAPE, _ATTR_LINES_SHAPE,
 _ATTR_LINES_REVERSED_SHAPE, _QUOTED_ASSIGN_SHAPE, _ASSIGN_SHAPE, _HEADER_SHAPE, _FLAG_SHAPE, _QUOTED_FLAG_SHAPE,
 _ESCAPED_MEMBER_SHAPE, _TOML_SHAPE, _XML_SHAPE, _CDATA_SHAPE) = _NAMED_SHAPES
# A user's password after a colon, as curl's --user admin:<password>, --proxy-user, -U and -u, also attached as in
# -uadmin:<password>, hold it, quoted or bare, and so does httpie's -a after http, https or httpie: the password alone
# is cut, whatever it starts with. rsync's -a takes no user, so rsync -a host:data keeps its source.
_USER_SHAPE = re.compile(r'(?:(?<![\w-])(?:--(?:proxy-)?user|-[uU])(?:\'\s*,\s*\'|"\s*,\s*"|=|\s+)'
                         r'|(?<![\w-])-[uU](?=[^\s=\'",-])'
                         r'|(?<![\w/.:-])(?:https?|httpie)(?=[\s"\',])[^\n]{0,400}?(?<![\w-])-a'
                         r'(?:\'\s*,\s*\'|"\s*,\s*"|=|\s+))'
                         r'["\']?(?P<user>[^\s:"\',\]]*):(?P<value>[^\s"\',\]]+)')
# A command's own flag that takes a key: openssl's -k passphrase and -K raw key, redis-cli's -a password, and the -p
# password of sshpass and mongosh. curl's -k and ssh's -p take no key, so each cuts its word only after its own command.
_OPENSSL_K_SHAPE = re.compile(r'(?<![\w-])(?:openssl\b[^\n]{0,400}?(?<![\w-])-[kK]'
                              r'|redis-cli\b[^\n]{0,400}?(?<![\w-])-a'
                              r'|(?:sshpass|mongosh)\b[^\n]{0,400}?(?<![\w-])-p)'
                              r'(?:\s+|=|\'\s*,\s*\'|"\s*,\s*")["\']?(?P<value>(?!-)[^\s"\',\]]+)')
# smbclient's -U user%<password>: the password alone is cut.
_SMB_SHAPE = re.compile(r'(?<![\w-])smbclient\b[^\n]{0,400}?(?<![\w-])(?:-U|--user)(?:\s+|=|\'\s*,\s*\'|"\s*,\s*")'
                        r'["\']?[^\s%"\',\]]*%(?P<value>[^\s"\',\]]+)')
# A DSN's password with no scheme before it, as user:<password>@tcp(host)/db, @unix(...)/db or @/db hold it, and as
# Snowflake's user:<password>@account/db and user:<password>@host:5432/db do: the password alone is cut. It may hold
# "@", so it ends at the "@" that the host follows.
_GO_DSN_SHAPE = re.compile(r'(?<![\w.:/@-])[A-Za-z0-9_.-]{1,64}:(?P<value>[^\s/]{1,128}?)@'
                           r'(?:[a-z][a-z0-9-]{0,15}\(|/|[A-Za-z0-9_.-]+(?::[0-9]{1,5})?/)')
# Oracle's user/<password>@//host/service, or @service: the password alone is cut.
_ORACLE_SHAPE = re.compile(r'(?<![\w/@.:-])[A-Za-z][A-Za-z0-9_$#.-]{0,30}/(?P<value>[^\s/@]{1,128})@(?://|(?=[A-Za-z]))')
# Oracle's JDBC form, jdbc:oracle:thin:user/<password>@host: the password alone is cut.
_JDBC_ORACLE_SHAPE = re.compile(r'(?i)jdbc:oracle:[a-z0-9]{1,10}:[A-Za-z][A-Za-z0-9_$#.-]{0,30}/(?P<value>[^\s/@]{1,128})@')
_KEY_SHAPES = _SCANNER_SHAPES + _NAMED_SHAPES + [_USER_SHAPE, _OPENSSL_K_SHAPE, _SMB_SHAPE, _GO_DSN_SHAPE, _ORACLE_SHAPE,
                                                 _JDBC_ORACLE_SHAPE]
# The shapes whose name a line that gives SecureString as a type can make a credential's: --value's, and Value's.
_SECURE_SHAPES = (_FLAG_SHAPE, _QUOTED_FLAG_SHAPE, _MEMBER_SHAPE, _SQ_MEMBER_SHAPE, _QUOTED_ASSIGN_SHAPE, _ASSIGN_SHAPE,
                  _ESCAPED_MEMBER_SHAPE)
# The header shape read again after every other shape (_cut_after_names): at every name, without the first pass's
# lookahead, and with its value looked at, not taken in, so a key that a colon follows, as api_key: <key>: invalid
# format, is cut under a credential's name, and no name is swallowed. Its value holds no colon.
_HEADER_AGAIN_SHAPE = re.compile(_HEADER_NAME + _HEADER_BEFORE
                                 + r'(?=(?P<value>' + _HEADER_VALUE + r'[^\s,;"\'<>}:]+))')
# A name that holds other names, as auth: config: secret_key: does: a chain link of plain words under it is a name, and
# under any other credential name, as password or token, it's the key.
_CONTAINER_WORDS = frozenset({"auth", "authentication", "config", "configuration", "credentials", "credential", "creds",
                              "settings", "options"})
_KEY_SPARE_SHAPES = (_MEMBER_SHAPE, _SQ_MEMBER_SHAPE, _ESCAPED_MEMBER_SHAPE, _HEADER_SHAPE,  # "key" may name a thing
                     _HEADER_AGAIN_SHAPE)
_DIGIT = re.compile(r"[0-9]")
# What the scanner lets pass: a digest named in the gap, and a value that is all a stand-in, not a key (_stand_in).
_DIGEST_WORDS = re.compile(r"sha-?(?:1|256)|hash|digest|checksum", re.I)
# The four stand-in forms, each holding a name or plain words: ${NAME} or ${name}, with a default of plain words as
# in ${token:-unset}; an all-capitals $NAME; <plain words>; and %s or %(name)s.
_PLAIN = r"[A-Za-z]+(?:[ _-][A-Za-z]+)*"
# A shell default of plain words after "${NAME:", as -unset} in ${token:-unset}: the one header value inside ${...}
# that stays readable. Any other value there, as a key after ${API_KEY:-, is cut.
_SHELL_DEFAULT = re.compile(r"[-=?+](?:" + _PLAIN + r")?\}")
# A value of plain words that another "Name:" follows is a name in a chain, as config in auth: config: secret_key:.
_CHAIN_LINK = re.compile(r':[ \t]*["\']?(?P<name>[A-Za-z_][A-Za-z0-9_.-]{0,60})["\']?:')
_PLAIN_WORDS = re.compile(_PLAIN)
_ENV_NAME = r"(?:[A-Z]+(?:_[A-Z]+)*|[a-z]+(?:_[a-z]+)*)(?:_[0-9]+)?"
_STAND_IN = re.compile(r"\$\{" + _ENV_NAME + r"(?::?[-=?+](?:" + _PLAIN + r")?)?\}|\$[A-Z]+(?:_[A-Z]+)*(?:_[0-9]+)?"
                       r"|<" + _PLAIN + r">|%(?:\([A-Za-z_][A-Za-z0-9_]*\))?[sdr]")


def _words(key: str) -> list[str]:
    snake = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", key)
    return [word for word in re.split(r"[^a-z0-9]+", snake.lower()) if word]


def _refused(key: str) -> bool:
    words = _words(key)
    if len(words) > 1 and words[-1] in _LABEL_WORDS:
        return False
    if any(word in _REFUSED_WORDS for word in words):
        return True
    return any(tuple(words[i:i + len(phrase)]) == phrase for phrase in _REFUSED_PHRASES for i in range(len(words)))


def _name_words(name: str) -> list[str]:
    """``name``'s words as the name rule reads them: a trailing number dropped, as from password2, and a trailing "s"
    dropped when that leaves a word of _KEY_WORDS, as from tokens."""
    words = []
    for word in _words(name):
        word = word.rstrip("0123456789") or word
        words.append(word[:-1] if word.endswith("s") and word[:-1] in _KEY_WORDS else word)
    return words


def _names_a_key(name: str, known: frozenset = _KEY_WORDS) -> bool:
    """True when ``name`` names something that would hold a key, by the helper's rule (_refused) widened for a child's
    own content: a word of ``known``, read by _name_words, or one of _KEY_PHRASES, word by word. A name that ends in a
    label word names a thing without holding it, as in _refused."""
    words = _name_words(name)
    if len(words) > 1 and words[-1] in _LABEL_WORDS:
        return False
    if any(word in known or _joined(word) for word in words):
        return True
    return any(tuple(words[i:i + len(phrase)]) == phrase for phrase in _KEY_PHRASES for i in range(len(words)))


def _counts_tokens(name: str) -> bool:
    """True for a count of tokens, as max_tokens, input_tokens or cache_read_input_tokens: "tokens" after count words
    alone (_PLURAL_COUNT_WORDS), or "token" after _COUNT_WORDS alone, so read_token is no count."""
    words = _words(name)
    if len(words) < 2 or words[-1] not in ("token", "tokens"):
        return False
    return all(word in (_PLURAL_COUNT_WORDS if words[-1] == "tokens" else _COUNT_WORDS) for word in words[:-1])


_PROBED: dict = {}  # each name's answer from _shapes_name_a_key, so a name said many times is probed once


def _shapes_name_a_key(name: str) -> bool:
    """True when the scanner's name-then-value shapes cut a stand-in value beside ``name``, as in a said line."""
    known = _PROBED.get(name)
    if known is None:
        probe = json.dumps(name, ensure_ascii=False) + ": " + json.dumps(_PROBE)
        known = _PROBE not in _scrub(probe, _SCANNER_SHAPES)
        if len(_PROBED) >= 4096:
            _PROBED.clear()
        _PROBED[name] = known
    return known


def _holds_key_name(name: str) -> bool:
    """True when a value under ``name`` is cut, whatever its type: the name rule (_names_a_key) or the scanner's
    name-then-value shapes say the name names a key."""
    return _names_a_key(name) or _shapes_name_a_key(name)


def _joined(word: str) -> bool:
    """True for one word glued onto a word of _JOINED_ENDS, as dbtoken or masterkeys, unless it's one of _NOT_JOINED."""
    word = word[:-1] if word.endswith("s") and not word.endswith("ss") else word
    return word not in _NOT_JOINED and any(word.endswith(end) and len(word) > len(end) for end in _JOINED_ENDS)


def _credential_name(name: str, known: frozenset = _CREDENTIAL_WORDS) -> bool:
    """True when ``name`` names a credential: a word of ``known``, read as _names_a_key reads, or the scanner's shapes
    say it names a key. A said line's member, header and NAME=VALUE ask this, so "url": and env= keep their values."""
    return _names_a_key(name, known) or _shapes_name_a_key(name)


def _credential_flag(name: str) -> bool:
    """True when a flag named ``name`` takes a credential, so the word after it is cut: it names one of
    _CREDENTIAL_FLAG_WORDS (_credential_name), and it doesn't take a path, as --key-file does."""
    if name.lower().endswith(_PATH_ENDINGS):
        return False
    return _credential_name(name, _CREDENTIAL_FLAG_WORDS)


def _secure_lines(text: str) -> tuple[list[int], list[int]]:
    """Where each line of ``text`` that gives SecureString as a type (_SECURE_STRING) starts and ends, in order. Each
    such line is found once, so this is one pass over ``text``."""
    starts: list[int] = []
    ends: list[int] = []
    for found in _SECURE_STRING.finditer(text):
        if ends and found.start() < ends[-1]:
            continue  # the same line as the last
        end = text.find("\n", found.end())
        starts.append(text.rfind("\n", 0, found.start()) + 1)
        ends.append(len(text) if end < 0 else end)
    return starts, ends


def _on_secure_line(lines: tuple[list[int], list[int]], at: int) -> bool:
    """True when ``at`` sits on one of the lines ``_secure_lines`` found."""
    starts, ends = lines
    index = bisect.bisect_right(starts, at) - 1
    return index >= 0 and at < ends[index]


def _stand_in(value: str) -> bool:
    """True when all of ``value`` is one of the four stand-in forms (_STAND_IN), holding a name or plain words and
    nothing key-like, as ${API_KEY}, $DB_PASSWORD, <your key> or %s. A placeholder word, alone or with anything
    added as in changeme123, is no stand-in: a value that could be either is cut, since a cut stand-in costs a word
    and a kept password leaks."""
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        value = value[1:-1]  # a quoted value after a scheme word or a tag, as Token "<value>", is read without its quotes
    return bool(_STAND_IN.fullmatch(value)) and not _KEY_RUN.search(value)


_INNER_NAME = re.compile(r'(?<![A-Za-z0-9_./-])(?P<name>[A-Za-z_][A-Za-z0-9_.-]{0,80})(?:=(?!=)|:)')


def _reread(value: str) -> str:
    """A kept NAME=VALUE's value with a key inside it cut, as ?api_key=<key> in a kept url= or query= holds it: all
    after the first name in it that names a credential (_credential_name), unless that is a stand-in, a word of
    status or a count. It's one pass, so the value is read again once, in time linear in its length."""
    for inner in _INNER_NAME.finditer(value):
        name = inner.group("name")
        if not _credential_name(name):
            continue
        if inner.start() >= 2 and value.startswith("${", inner.start() - 2) and _SHELL_DEFAULT.match(value, inner.end()):
            continue  # a shell default of plain words, as ${token:-unset}, names no key
        rest = value[inner.end():]
        if rest and not (_stand_in(rest) or _STATUS.fullmatch(rest)
                         or (_counts_tokens(name) and _NUMBER.fullmatch(rest))):
            return value[:inner.end()] + "[cut]"
    return value


def _decoded(name: str) -> str:
    """A name as text holds it, with any JSON escapes read and unseen characters gone."""
    try:
        name = json.loads(f'"{name}"')
    except ValueError:
        pass
    return "".join(ch for ch in name if unicodedata.category(ch)[0] != "C")


def _spared_by_name(match: re.Match, secure_value: bool = False) -> bool:
    """True when a named shape's match keeps its value: its name names no key (a value field's or a pair's), or no
    credential (a member's, a header's, NAME=VALUE's or a flag's, where ``secure_value`` makes --value or Value one,
    on a line that gives SecureString as a type); all of the value is a stand-in, a word of status or a count of
    tokens; or, in a member or a header, the name is "key" and the value has no digit and nothing key-like, so it
    names a thing."""
    groups = match.re.groupindex
    if "flag" not in groups and "name" not in groups:
        return False
    value = match.group("value")
    name = match.group("flag") if "flag" in groups else _decoded(match.group("name"))
    if "flag" in groups:
        names = _credential_flag(name) or (secure_value and name.lower() == "value")
    else:
        names = _holds_key_name(name) if match.re in (_LABEL_SHAPE, _PAIR_SHAPE) else (
            _credential_name(name) or (secure_value and name.lower() == "value"))
    if not names:
        return True
    if match.re in (_HEADER_SHAPE, _HEADER_AGAIN_SHAPE) and match.start() >= 2 and (
            match.string.startswith("${", match.start() - 2) and _SHELL_DEFAULT.match(match.string, match.start("value"))):
        return True  # a shell default of plain words, as ${token:-unset}, names no key
    if match.re is _HEADER_AGAIN_SHAPE and _PLAIN_WORDS.fullmatch(value) and not _KEY_RUN.search(value) and (
            all(word in _CONTAINER_WORDS for word in _words(name) or ["?"])):
        link = _CHAIN_LINK.match(match.string, match.end("value"))
        if link and all(word in _CONTAINER_WORDS for word in _words(value) or ["?"]):
            # A link in a chain under a container holds no key only when it's a container word itself, as config in
            # auth: config: secret_key:. Any other plain link there, as aws in auth: aws: secret_key:, is cut, as the
            # key it may be, even when a credential's name follows it.
            return True
    if _stand_in(value) or _STATUS.fullmatch(value.strip().rstrip(".!")) or (
            _counts_tokens(name) and _NUMBER.fullmatch(value)):
        return True
    # Under "key", only a member or a header can name a thing, as {"key": "region"} does, and only with no digit and
    # nothing key-like: after a flag, in a pair or beside a value field, the value under "key" is the key.
    return (match.re in _KEY_SPARE_SHAPES and name.strip().lower() == "key" and not _DIGIT.search(value)
            and not _KEY_RUN.search(value))


def _word_before_status(match: re.Match) -> tuple[int, int] | None:
    """The span of the one word read as a scheme under an authorization name when the value after it is a word of
    status, as in Authorization: <key> expired: that word is the value, and the key, unless it's a stand-in or a word
    of status itself. None for any other match."""
    if "any" not in match.re.groupindex or not match.group("any"):
        return None
    if not _STATUS.fullmatch(match.group("value").strip().rstrip(".!")):
        return None
    word = match.group("any")
    if _stand_in(word) or _STATUS.fullmatch(word):
        return None
    return match.span("any")


def _refused_keys(value: Any, path: str = "") -> list[str]:
    """Every key in ``value``, at any depth, that the helper refuses, by its path: names, never values."""
    found: list[str] = []
    if isinstance(value, dict):
        for key, inner in value.items():
            here = f"{path}.{key}" if path else str(key)
            if _refused(str(key)):
                found.append(here)
            found += _refused_keys(inner, here)
    elif isinstance(value, (list, tuple)):
        for inner in value:
            found += _refused_keys(inner, path)
    return found


def _scrub(text: str, shapes: list | None = None) -> str:
    """``text`` with every key shape cut out (for a shape with a value part, the value alone), or each of ``shapes``."""
    secure: tuple[list[int], list[int]] = ([], [])  # the lines that give SecureString as a type, for _SECURE_SHAPES

    def cut(match: re.Match, depth: int = 2) -> str:
        if "value" not in match.re.groupindex:
            return "[cut]"
        secure_value = bool(secure[0]) and _on_secure_line(secure, match.start())
        if _spared_by_name(match, secure_value):  # a name that names no key, a stand-in, a count, or a thing named under "key"
            word = _word_before_status(match)
            if word:  # the word read as a scheme is the value, as in Authorization: <key> expired
                start, end = word[0] - match.start(), word[1] - match.start()
                return match.group(0)[:start] + "[cut]" + match.group(0)[end:]
            if match.re in (_ASSIGN_SHAPE, _HEADER_SHAPE):  # a kept value is read again, once, for a key inside it
                start = match.start("value") - match.start()
                return match.group(0)[:start] + _reread(match.group("value"))
            if match.re is _ESCAPED_MEMBER_SHAPE and depth:  # a kept value may hold a member escaped once more
                start, end = match.start("value") - match.start(), match.end("value") - match.start()
                inner = _ESCAPED_MEMBER_SHAPE.sub(lambda m: cut(m, depth - 1), match.group("value"))
                return match.group(0)[:start] + inner + match.group(0)[end:]
            return match.group(0)
        # A digest word in the gap, or a stand-in for the value, spares the match. Both checks apply to every
        # shape with a gap, and to no other shape.
        if "gap" in match.re.groupindex and (_DIGEST_WORDS.search(match.group("gap") or "")
                                             or _stand_in(match.group("value"))):
            return match.group(0)
        start, end = match.start("value") - match.start(), match.end("value") - match.start()
        return match.group(0)[:start] + "[cut]" + match.group(0)[end:]
    for shape in _KEY_SHAPES if shapes is None else shapes:
        # The lines are read again for each such shape, since the shapes before it moved the text's offsets.
        secure = _secure_lines(text) if shape in _SECURE_SHAPES and "ecure" in text else ([], [])
        text = shape.sub(cut, text)
    return _cut_after_names(text) if shapes is None else text


def _cut_after_names(text: str) -> str:
    """``text`` with the header shape read again at every name (_HEADER_AGAIN_SHAPE), so a key that a colon follows is
    cut under a credential's name. The first pass has cut any inner key already, and this pass takes no value in, so
    it swallows no name. One pass, in time linear in the text."""
    asked: dict = {}  # each name's answer from _credential_name, so a name said many times is asked once
    cuts = []
    for match in _HEADER_AGAIN_SHAPE.finditer(text):
        name = match.group("name")
        if name not in asked:
            asked[name] = _credential_name(name)
        if not asked[name]:
            continue
        if not _spared_by_name(match):
            cuts.append((match.start("value"), match.end("value")))
        else:
            word = _word_before_status(match)
            if word:
                cuts.append(word)
    if not cuts:
        return text
    pieces, last = [], 0
    for start, end in cuts:
        if start >= last:
            pieces += [text[last:start], "[cut]"]
            last = end
    return "".join(pieces) + text[last:]


scrub = _scrub  # the same scrub, for a log line that quotes an exception


class PluginRefusal(Exception):
    """Raise this from a plugin's server to stop its dock with words meant for the buyer: coreforged_status shows
    them, with any key shape cut. Any other exception shows only its type there."""


def tool_error(category: str, message: str, *, retryable: bool | None = None,
               tried: str | list[str] | None = None, partial: Any = None, **detail: Any) -> dict[str, Any]:
    """The body for a failure a tool knows about, as a plain dict.

    ``retryable`` defaults to True for a transient failure and to False for the rest. A business-rule
    failure is never retryable, so asking for one raises. ``tried`` (a sentence, or a list of them) and
    ``partial`` join the body only when there is something to say. Any other keyword joins it as
    detail, unless its name says it would hold a credential, a request's contents or a stack trace.
    Every refusal names keys, never their values.
    """
    if not isinstance(category, str) or category not in CATEGORIES:
        raise ValueError("errorCategory must be one of: " + ", ".join(CATEGORIES))
    if not isinstance(message, str):
        raise TypeError("a failure's sentence must be a string")
    if not message.strip():
        raise ValueError("a failure's sentence can't be empty")
    if retryable is None:
        retryable = category == "transient"
    elif not isinstance(retryable, bool):
        raise TypeError("retryable must be True, False or None")
    if category == "business" and retryable:
        raise ValueError("a business-rule failure is never retryable")
    taken = sorted(set(detail) & _OWN_KEYS)
    if taken:
        raise ValueError("detail can't set the body's own keys: " + ", ".join(taken))
    refused = _refused_keys(detail)
    if refused:
        raise ValueError("detail keys that would hold a credential, a request or a stack trace: "
                         + ", ".join(refused))
    body: dict[str, Any] = {"error": message, "errorCategory": category, "isRetryable": retryable}
    if tried is not None:
        steps = [tried] if isinstance(tried, str) else list(tried)
        if not all(isinstance(step, str) for step in steps):
            raise TypeError("tried must be a sentence or a list of sentences")
        if steps:
            body["tried"] = steps
    if partial is not None:
        body["partial"] = partial
    body.update(detail)
    return body


def _log(text: str) -> None:
    """One entry in the server's log, which is stderr."""
    stream = sys.stderr
    if stream is None:  # with no stderr, print would fall back to stdout, which carries the protocol
        return
    try:
        print(text.rstrip("\n"), file=stream)
    except (OSError, ValueError):  # a broken stderr must not stop the answer
        pass


def _flag(result: Any, tool: str = "tool") -> Any:
    """A failure's body as MCP's error result; anything else as it came. A failure dict holding a key the helper
    refuses goes out as the internal shape instead, and the log names the keys, never their values."""
    if isinstance(result, dict) and "errorCategory" in result:
        refused = _refused_keys({key: value for key, value in result.items() if key not in _OWN_KEYS})
        if refused:
            _log(f"{tool} answered a failure holding {', '.join(refused)}, which never goes out; "
                 "the internal shape went instead.")
            result = tool_error("internal", INTERNAL_SENTENCE.format(tool=tool, fault="a key it may not send"))
        text = json.dumps(result, indent=2, ensure_ascii=False, default=str)
        return CallToolResult(isError=True, content=[TextContent(type="text", text=text)],
                              structuredContent=json.loads(text))
    return result


_PLAIN_TYPE_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,79}")
UNNAMED_FAULT = "an error with no plain name"  # DRAFT: the words for a fault whose type name isn't plain


def type_name(exc: BaseException) -> str:
    """An exception's type name, for an answer or a log line: the name when it's a plain identifier, and otherwise
    a fixed phrase, since code can give its class any name, a newline and a command included."""
    name = type(exc).__name__  # a plain identifier can still be a key, such as ghp_ and 36 letters, so it's scrubbed too
    return (name if isinstance(name, str) and _PLAIN_TYPE_NAME.fullmatch(name) and _scrub(name) == name
            else UNNAMED_FAULT)


def _fault(tool: str, exc: Exception) -> CallToolResult:
    """The internal shape for an exception. Its traceback goes to stderr, the AI app's MCP log, with every key
    shape cut out: the frames and the type stay, and a key the message quoted doesn't."""
    trace = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    _log(f"{tool} stopped on {type_name(exc)}; its traceback follows.\n" + _scrub(trace))
    return _flag(tool_error("internal", INTERNAL_SENTENCE.format(tool=tool, fault=type_name(exc))), tool)


def unflagged(fn: Callable[..., Any]) -> Callable[..., Any] | None:
    """The tool's own function when ``fn`` is flag_failures' wrapper of it, else None."""
    return getattr(fn, "__unflagged__", None)


def flag_failures(fn: Callable[..., Any], tool_name: str | None = None,
                  around: Callable[[], Any] | None = None) -> Callable[..., Any]:
    """``fn``, a tool's function, wrapped for registration under ``tool_name`` (``fn``'s name by default).

    A returned ``tool_error`` body goes out as MCP's error result, a success goes out untouched, and an
    exception goes out in the internal shape. The wrapper keeps ``fn``'s kind (a coroutine function
    stays one), its name and its signature, so FastMCP reads the same parameters from it. A
    KeyboardInterrupt, a SystemExit or a cancellation passes through. ``around``, when given, makes a context
    the call runs inside (the principal a docked tool runs as), so the one wrapper still holds ``fn`` itself.

    A tool whose return annotation gives it an output schema (``-> str`` does) can't send a failure
    this way, because FastMCP checks a returned error result against that schema. Annotate such a
    tool ``-> dict``.
    """
    tool = tool_name or getattr(fn, "__name__", "tool")
    if inspect.iscoroutinefunction(fn):
        @functools.wraps(fn)
        async def flagged(*args: Any, **kwargs: Any) -> Any:
            try:
                with around() if around else nullcontext():
                    result = await fn(*args, **kwargs)
            except Exception as exc:
                return _fault(tool, exc)
            return _flag(result, tool)
    else:
        @functools.wraps(fn)
        def flagged(*args: Any, **kwargs: Any) -> Any:
            try:
                with around() if around else nullcontext():
                    result = fn(*args, **kwargs)
            except Exception as exc:
                return _fault(tool, exc)
            return _flag(result, tool)
    flagged.__unflagged__ = fn
    return flagged
