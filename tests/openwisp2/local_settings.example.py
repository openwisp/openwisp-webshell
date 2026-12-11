# RENAME THIS FILE TO local_settings.py IF YOU NEED TO CUSTOMIZE SOME SETTINGS
# BUT DO NOT COMMIT

# Restrict development WebSocket origins to local hostnames.
ALLOWED_HOSTS = ["127.0.0.1", "localhost", "testserver"]

# DATABASES = {
#    'default': {
#        'ENGINE': 'openwisp_utils.db.backends.spatialite',
#        'NAME': 'openwisp-webshell.db',
#        'USER': '',
#        'PASSWORD': '',
#        'HOST': '',
#        'PORT': ''
#    },
# }
