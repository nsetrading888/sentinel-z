from SmartApi import SmartConnect
import pyotp
from config.settings import settings

totp = pyotp.TOTP(settings.angel_totp_secret).now()
api = SmartConnect(api_key=settings.angel_api_key)
api.generateSession(settings.angel_client_id, settings.angel_password, totp)

token = "67279"
symbol = "BANKNIFTY26MAY2655400PE"

data = api.ltpData("NFO", symbol, token)
print("LTP Response:", data)