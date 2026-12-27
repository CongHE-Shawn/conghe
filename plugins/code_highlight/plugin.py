def head_extra(value, **ctx):
    return (value or "") + '<link rel="stylesheet" href="/static/code.css">'

def footer_extra(value, **ctx):
    return (value or "") + '<script src="/static/code.js" defer></script>'

def register(api):
    api.add_filter("head_extra", head_extra, 20)
    api.add_filter("footer_extra", footer_extra, 20)
