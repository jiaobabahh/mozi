"""Exchange a single-use wx.login code. Only a scoped pseudonym leaves this module."""
import json
import os
from http.client import HTTPException as UpstreamError, HTTPSConnection
from urllib.parse import urlencode

from fastapi import HTTPException

from .store import digest


def credentials():
    return (os.getenv('MOZI_WECHAT_APP_ID','').strip(),
            os.getenv('MOZI_WECHAT_APP_SECRET','').strip())


def exchange_code(code):
    app_id, secret = credentials()
    if not app_id or not secret:
        raise HTTPException(503,'服务端尚未配置微信登录')
    code = code.strip()
    if not code:
        raise HTTPException(422,'请重新获取微信登录凭证')
    params = urlencode({'appid':app_id, 'secret':secret, 'js_code':code,
                        'grant_type':'authorization_code'})
    conn = HTTPSConnection('api.weixin.qq.com',timeout=5)
    try:
        conn.request('GET','/sns/jscode2session?'+params)
        response = conn.getresponse()
        if response.status!=200:
            raise HTTPException(502,'微信登录服务暂时不可用，请稍后重试')
        result = json.loads(response.read(16384))
    except (OSError,UpstreamError,ValueError):
        raise HTTPException(502,'微信登录服务连接失败，请稍后重试') from None
    finally:
        conn.close()
    if not isinstance(result,dict):
        raise HTTPException(502,'微信登录服务返回异常')
    error = result.get('errcode',0)
    if error==45011:
        raise HTTPException(429,'微信登录过于频繁，请稍后再试')
    if error in (40029,40163,40226):
        raise HTTPException(401,'微信登录凭证无效，请重新登录')
    subject = result.get('openid')
    if error!=0 or not isinstance(subject,str) or not subject.strip() or not result.get('session_key'):
        raise HTTPException(502,'微信登录未完成，请稍后重试')
    return digest('wechat-v1:'+app_id+':'+subject)
