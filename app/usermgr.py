"""
Manage login information in a simple json file
Fields:
    username  string
    email     string
    passwordHash string (bcrypt hash of the password)
    deleted   boolean (indicates if the user is deleted, default false)
    jwt_token string (stores the JWT token for the user, optional) 
    created_date string (ISO format timestamp of when the user was created)
    updated_date string (ISO format timestamp of when the user was last updated)

Methods:
    load_users(): Loads user data from the JSON file and returns it as a dictionary.
    save_users(): Saves the current user data to the JSON file.
    add_user(username, email, password): Adds a new user with the given username, email and password. 
    The password is hashed before being stored. Raises a ValueError if the username already exists.
    verify_user(username, password): Verifies a user's credentials by checking if the username exists and if the provided password matches the stored hashed password. Returns True if the credentials are valid, False otherwise.
    update_password(username, password): Updates the password for an existing user. 
    The new password is hashed before being stored. Raises a ValueError if the username does not exist.

Note:   A user superadmin needs to be added on first run with username. 
        The username and password for the superadmin user are set in the config.ini file.
        This user can then be used to manage other users in the system.
        You should change the password for the superadmin user after the first login to ensure security.
"""
import json
import configparser

from datetime import datetime
import os
import logging

from .hash_passwords import HashPasswords

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

data_folder = './app/data'  
data_file = 'users_data.json'
failed_attempts_limit = 0
lockout_duration_minutes = 0


class UserManager():
    def __init__(self):
        # read ini file
        config = configparser.ConfigParser()
        config.read('./app/config.ini')
        if 'Users' in config:
            self.data_folder = config.get('Users', 'default_folder', fallback=data_folder)
            self.data_file = config.get('Users', 'default_file', fallback=data_file)    
            self.failed_attempts_limit = config.getint('Users', 'failed_attempts_limit', fallback=5)
            self.lockout_duration_minutes = config.getint('Users', 'lockout_duration_minutes', fallback=15)
        else:
            self.failed_attempts_limit = 5
            self.lockout_duration_minutes = 15

        if not os.path.exists(data_folder):
            os.makedirs(data_folder)

        self.data_file = os.path.join(data_folder, data_file)
        self.users = self.load_users()
        if len(self.users) == 0:
            # Add superadmin user on first run
            superadmin_username = config.get('Users', 'superuser_username', fallback='superadmin')
            superadmin_password = config.get('Users', 'superuser_password', fallback='superadmin')
            superadmin_email = config.get('Users', 'superuser_email', fallback='superadmin@example.com')
            self.add_user(superadmin_username, superadmin_email, superadmin_password)
        logging.info(f"UserManager initialized with data file: {self.data_file}, failed_attempts_limit: {self.failed_attempts_limit}, lockout_duration_minutes: {self.lockout_duration_minutes}")
    
    def get_user_email(self, username):
        self.users = self.load_users()
        if username not in self.users:
            raise ValueError("Username does not exist")
        email = self.users[username].get('email', '')
        return email
    
    def hashPassword(self, password):
        hashmgr = HashPasswords()
        return hashmgr.hash_password(password)
    
    def verify_password(self, plain_password, hashed_password):
        hashmgr = HashPasswords()
        return hashmgr.verify_password(plain_password, hashed_password) 

    def load_users(self):
        if not os.path.exists(self.data_file):
            return {}
        with open(self.data_file, 'r') as f:
            return json.load(f)

    def save_users(self):
        with open(self.data_file, 'w') as f:
            json.dump(self.users, f, indent=4)
            
    def list_users(self, include_deleted=False):
        self.users = self.load_users()
        if include_deleted:
            return self.users
        # Return only non-deleted users
        return {k: v for k, v in self.users.items() if not v.get('deleted', False)}
    
    def add_user(self, username, email, password):
        self.users = self.load_users()
        if username in self.users:
            raise ValueError("Username already exists")
        hashed_password = self.hashPassword(password)
        created_date = datetime.now().isoformat()
        self.users[username] = {
            "email": email,
            "passwordHash": hashed_password,
            "deleted": False,
            "jwt_token": None,
            "created_date": created_date,
            "updated_date": created_date
        }
        logging.info(f"Added user: {username} with email: {email} ")
        self.save_users()

    def verify_user(self, username, password):
        self.users = self.load_users()
        if username not in self.users or self.users[username].get('deleted', False):
            return False
        return self.verify_password(password, self.users[username]['passwordHash'])

    def get_user(self, username):
        self.users = self.load_users()
        if username not in self.users:
            raise ValueError("Username does not exist")
        return self.users[username]
    
    def update_user(self, username, email, password):
        self.users = self.load_users()
        if username not in self.users:
            raise ValueError("Username does not exist")
        hashed_password = self.hashPassword(password)
        self.users[username] = {
            "email": email,
            "passwordHash": hashed_password,
            "created_date": self.users[username]['created_date'], # Keep original creation date
            "updated_date": datetime.now().isoformat() # Add last updated timestamp
        }
        self.save_users()

    def update_user_email(self, username, email):
        self.users = self.load_users()
        if username not in self.users:
            raise ValueError("Username does not exist")
        self.users[username]['email'] = email
        self.users[username]['updated_date'] = datetime.now().isoformat() # Add last updated timestamp
        self.save_users()
        
    def delete_user(self, username):
        self.users = self.load_users()
        if username not in self.users:
            raise ValueError("Username does not exist")
        self.users[username]['deleted'] = True
        self.users[username]['updated_date'] = datetime.now().isoformat() # Add last updated timestamp
        self.save_users()

    def update_jwt_token(self, username, token):
        self.users = self.load_users()
        if username not in self.users:
            raise ValueError("Username does not exist")
        self.users[username]['jwt_token'] = token
        self.users[username]['updated_date'] = datetime.now().isoformat() # Add last updated timestamp
        self.save_users()

    def update_password(self, username, password):
        self.users = self.load_users()
        if username not in self.users:
            raise ValueError("Username does not exist")
        hashed_password = self.hashPassword(password)
        self.users[username]['passwordHash'] = hashed_password
        self.users[username]['updated_date'] = datetime.now().isoformat() # Add last updated timestamp
        self.save_users()

    def get_jwt_token(self, username):
        self.users = self.load_users()
        if username not in self.users:
            raise ValueError("Username does not exist")
        return self.users[username].get('jwt_token', None)
    
# main module entry point 
# for testing purposes 
if __name__ == "__main__":
    usrmanager = UserManager()
    users = usrmanager.list_users(True)
    print(users)

    user = usrmanager.get_user('admin')
    print(user)
    jwt_token = usrmanager.get_jwt_token('admin')
    print(jwt_token)

    usrmanager.update_password('admin', 'GateStorSP7K')
