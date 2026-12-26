"""Split one compact observation object from its attached first DSL line."""
import json

def split_joined_observation(line):
    # String escaping, nested objects and Unicode belong to the JSON parser.
    # Shape validation remains with the existing observation parser.
    if not line.startswith('{'):
        return line, None
    try:
        _, end = json.JSONDecoder().raw_decode(line)
    except (ValueError, RecursionError):
        return line, None
    tail = line[end:]
    if not tail.strip():
        return line, None
    return line[:end], tail

def observation_is_open(text):
    """Report an unclosed initial JSON object without treating quoted braces as structure."""
    if not text.startswith('{'):
        return False
    stack = []
    quoted = escaped = False
    for ch in text:
        if quoted:
            if ch in '\r\n':
                return False  # raw line breaks are illegal inside JSON strings
            if escaped:
                escaped = False
            elif ch == '\\':
                escaped = True
            elif ch == '"':
                quoted = False
        elif ch == '"':
            quoted = True
        elif ch in '{[':
            stack.append(ch)
        elif ch in '}]':
            if not stack or stack.pop() != {'}':'{',']':'['}[ch]:
                return False
            if not stack:
                return False  # object ended; following characters belong to the DSL parser
    return bool(stack)
