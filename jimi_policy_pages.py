"""Public page paths for a published JIMI policy, shared by the two readers."""

import re


# 手机和桌面端共用这段路径生成规则。缺少有效的 Word 元数据就返回空元组，由阅读器
# 决定如何显示备用正文。若调整页数上限，同步检查服务端导入限制与公开图片路由。
def policy_page_paths(document, kind):
    documents = document.get("word_documents")
    if not isinstance(documents, dict) or not isinstance(documents.get(kind), dict):
        return ()
    info = documents[kind]
    identifier, count = info.get("id"), info.get("pages")
    if (not isinstance(identifier, str) or not re.fullmatch(r"[0-9a-f]{64}", identifier)
            or type(count) is not int or not 1 <= count <= 60):
        return ()
    return tuple(f"/api/policies/assets/{identifier}/{number}.png" for number in range(1, count + 1))
