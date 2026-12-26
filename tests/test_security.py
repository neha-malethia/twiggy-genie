import time
import unittest
import support  # noqa: F401  points the app at a temporary database
from app.commerce import Commerce, CommerceError
from app.security import RateLimiter

class SecurityTests(unittest.TestCase):
    def test_token_expiration_and_logout(self):
        c=Commerce(':memory:')
        t=c.create_user('veg',[],'Pune',300)
        c.db.execute('UPDATE users SET token_expires=?',(time.time()-1,));c.db.commit()
        with self.assertRaises(CommerceError): c.user(t)
        t=c.create_user('veg',[],'Pune',300);c.logout(t)
        with self.assertRaises(CommerceError): c.user(t)

    def test_rate_limit_window(self):
        limiter=RateLimiter(max_keys=2)
        self.assertTrue(limiter.allow('a',2,now=0))
        self.assertTrue(limiter.allow('a',2,now=1))
        self.assertFalse(limiter.allow('a',2,now=2))
        self.assertTrue(limiter.allow('a',2,now=61))

    def test_rate_limit_bounds_memory(self):
        limiter=RateLimiter(max_keys=1)
        self.assertTrue(limiter.allow('a',2,now=0))
        self.assertFalse(limiter.allow('b',2,now=1))
        self.assertTrue(limiter.allow('b',2,now=61))

class ChatErrorTests(unittest.TestCase):
    def test_internal_details_are_not_shown_but_config_errors_are(self):
        from app.server import chat_error
        secret=ExceptionGroup('wrapped',[ValueError('sqlite path /srv/twiggy.db token=abc')])
        self.assertNotIn('abc',chat_error(secret))
        self.assertIn('GEMINI_API_KEY',chat_error(RuntimeError('Set GEMINI_API_KEY to enable the AI chat.')))

if __name__=='__main__': unittest.main()
