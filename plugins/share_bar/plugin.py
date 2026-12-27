def post_footer(value, post=None, user=None, **ctx):
    if not post:
        return value
    return (value or "") + (
        '<div class="share-bar">'
        '<button type="button" class="btn ghost sm" data-copy-link>🔗 复制本文链接</button>'
        '<button type="button" class="btn ghost sm" data-native-share>📤 分享</button>'
        '<span class="share-hint">由「分享与复制」插件提供</span></div>'
    )

def register(api):
    api.add_filter("post_footer", post_footer, 20)
