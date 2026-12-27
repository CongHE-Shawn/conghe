def footer_extra(value, **ctx):
    return (value or "") + '<button type="button" class="back-top" id="backTop" title="回到顶部">↑</button>'

def register(api):
    api.add_filter("footer_extra", footer_extra, 10)
