"""What the user chose: who does the work, and the API keys. The keys are in the macOS Keychain, the rest in a small file."""
import json
import os
import re
import shutil
import urllib.error
import urllib.request

from . import claude, login, terra

FILE = login.FILE.with_name('settings.json')
MODELS = {  # with an API key: the name in the menu, and which key it needs
    terra.MODEL: ('GPT-6.1 Terra', 'OPENAI_API_KEY'),
    'claude-opus-5-6': ('Claude Opus 5.6', 'ANTHROPIC_API_KEY'),
    'claude-sonnet-5-6': ('Claude Sonnet 5.6', 'ANTHROPIC_API_KEY'),
    'claude-haiku-5-5': ('Claude Haiku 5.5', 'ANTHROPIC_API_KEY'),
}
COMPANY = dict(OPENAI_API_KEY='OpenAI', ANTHROPIC_API_KEY='Anthropic')
AGENTS = dict(claude='Claude Code', codex='Codex')
COLORS = dict(pink=(1, .16, .52), orange=(.96, .42, .05), green=(.1, .62, .3), teal=(.02, .58, .65), blue=(.13, .42, 1), purple=(.56, .28, .95),
              graphite=(.42, .44, .5))  # of the field and the pointer. White words have to be readable on each
CHOICES = dict(mode=('api', 'plan', 'agent'), model=tuple(MODELS), agent=tuple(AGENTS), color=tuple(COLORS))
LACKS = dict(api='No API key', plan='Not signed in', agent='Not installed')
FIRST = dict(mode='api', model=terra.MODEL, plan_model=terra.MODEL, agent='claude', agent_models={}, color='pink')


def load():
    try:
        saved = json.loads(FILE.read_text())
    except (OSError, ValueError):
        saved = {}
    saved = {**FIRST, **(saved if isinstance(saved, dict) else {})}
    for name, choices in CHOICES.items():
        if saved[name] not in choices:  # from another version
            saved[name] = FIRST[name]
    for name, kind in (('agent_models', dict), ('plan_model', str)):
        if not isinstance(saved[name], kind):
            saved[name] = FIRST[name]
    return saved


def save(**changes):
    FILE.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    new = FILE.with_suffix('.new')
    new.write_text(json.dumps({**load(), **changes}))
    new.replace(FILE)


def color():
    return COLORS[load()['color']]


def options():
    """The same for engine.run."""
    saved = load()
    if saved['mode'] == 'agent':
        return dict(agent=saved['agent'], model=saved['agent_models'].get(saved['agent']) or None, plan=False)
    if saved['mode'] == 'plan':
        return dict(agent=None, model=saved['plan_model'], plan=True)
    return dict(agent=None, model=None if saved['model'] == terra.MODEL else saved['model'], plan=False)


def ways():
    """Everything that can do the work, each as if it was chosen."""
    saved = load()
    return [{**saved, 'mode': 'api'}, {**saved, 'mode': 'plan'}, *({**saved, 'mode': 'agent', 'agent': agent} for agent in AGENTS)]


def parts(model):
    """The family, version and lower version in the name of a Claude model, or nothing."""
    return re.fullmatch(r'claude-([a-z]+)-(\d+)(?:-(\d{1,2}))?(?:-\d{8})?', model)


def title(model):
    if m := parts(model):
        return f'{m[1].title()} {m[2]}'+(f'.{m[3]}' if m[3] else '')
    m = re.fullmatch(r'gpt-([\d.]+)-([a-z]+)', model)
    return f'GPT-{m[1]} {m[2].title()}' if m else model


def newest(models):
    """Without the short names that only stand for one of the others. Those of Claude with the highest version first."""
    return sorted((x for x in dict.fromkeys(models) if re.search(r'\d', x)),
                  key=lambda x: (-int(m[2]), -int(m[3] or 0)) if (m := parts(x)) else (0, 0))


def names(saved):
    """What does the work, and its model, as the user reads them."""
    if saved['mode'] == 'plan':
        return 'ChatGPT plan', title(saved['plan_model'])
    model = saved['model'] if saved['mode'] == 'api' else saved['agent_models'].get(saved['agent'], '')
    if saved['mode'] == 'api':
        return 'API key', MODELS[model][0] if model in MODELS else title(model)
    return AGENTS[saved['agent']], title(model) or 'Default model'


def missing(saved=None):
    """What still has to be set before work can start, or nothing."""
    saved = saved or load()
    if saved['mode'] == 'agent':
        return '' if shutil.which(saved['agent']) else f'{AGENTS[saved["agent"]]} is not installed.'
    if saved['mode'] == 'plan':
        return '' if login.who() else 'Sign in with ChatGPT first.'
    name = MODELS[saved['model']][1]
    if has(name):
        return ''
    try:
        (terra if name == 'OPENAI_API_KEY' else claude).api_key()
        return ''
    except RuntimeError:
        return f'Add your {COMPANY[name]} API key first.'


def entry(name):
    import Security as sec
    return sec, {sec.kSecClass: sec.kSecClassGenericPassword, sec.kSecAttrService: login.NAME, sec.kSecAttrAccount: name}


def key(name):
    """A key from the Keychain, None without one."""
    sec, item = entry(name)
    status, data = sec.SecItemCopyMatching({**item, sec.kSecReturnData: True}, None)
    return bytes(data).decode() if status == 0 else None


def has(name):
    """Whether the Keychain has it. Reading the key itself makes macOS ask for a password in each new build of the app."""
    sec, item = entry(name)
    return sec.SecItemCopyMatching({**item, sec.kSecReturnAttributes: True}, None)[0] == 0


def keep(name, value):
    """Puts a key into the Keychain in place of the one before. An empty one only removes that."""
    sec, item = entry(name)
    status = sec.SecItemDelete(item)
    if status in (0, sec.errSecItemNotFound) and value:
        status, _ = sec.SecItemAdd({**item, sec.kSecValueData: value.encode()}, None)
    if status not in (0, sec.errSecItemNotFound):
        raise RuntimeError(f'the Keychain answered {status}')


def fault(name, value):
    """Why this key cannot be used, or nothing. It is only ever sent to the company it belongs to, for the list of its models."""
    if value.startswith('sk-ant-') != (name == 'ANTHROPIC_API_KEY') or not value.startswith('sk-') or value.startswith('sk-or-') or not value.isascii():
        return f'This is not an {COMPANY[name]} API key.'
    url, headers = (('https://api.anthropic.com/v1/models', {'x-api-key': value, 'anthropic-version': '2023-06-01'}) if name == 'ANTHROPIC_API_KEY'
                    else ('https://api.openai.com/v1/models', {'Authorization': 'Bearer '+value}))
    try:
        urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=10).close()
    except urllib.error.HTTPError as error:
        if error.code == 401:  # others say something about its rights or the service, not that it is wrong
            return f'{COMPANY[name]} does not accept this key.'
    except (OSError, ValueError):
        return f'{COMPANY[name]} could not be reached.'
    return ''


def records(folder):
    """The sessions on this Mac, and their size in bytes."""
    found = [x for x in folder.glob('mac-*') if x.is_dir() and not x.is_symlink()]
    size = 0
    for top in found:
        for where, _, files in os.walk(top):
            for file in files:
                try:
                    size += os.lstat(os.path.join(where, file)).st_size
                except OSError:
                    pass  # gone meanwhile
    return found, size
