"""
This module provides functionality for hashing passwords using the bcrypt algorithm. 
It includes a class `HashPasswords` with methods `hash_password` and `verify_password` 
that take plain text passwords as input and return hashed passwords or verification 
results accordingly. The hashing process involves generating a salt and
using it to hash the password securely.
"""
import base64
import os
import bcrypt

class HashPasswords:
    def __init__(self):
        pass
    
    def hash_password(self, plain_pwd: str) -> str:
        """
        Hash a password using bcrypt
        :param plain_pwd: The plain text password to hash
        :return: The hashed password as a string
        """
        # Generate a salt
        salt = bcrypt.gensalt()
        # convert plain_pwd to bytes
        pwd_bytes = plain_pwd.encode('utf-8')
        # Hash the password
        hashed_pwd = bcrypt.hashpw(pwd_bytes, salt)
        # Return the hashed password as a string
        return hashed_pwd.decode('utf-8')
    
    def verify_password(self, clear_text: str, hash_pwd: str) -> bool:
        """
        Verify user entered clear text password against the hashed password
        :param clear_text: The clear text password to verify
        :param hash_pwd: The hashed password to compare against
        :return: True if the passwords match, False otherwise
        """
        # Convert the clear text password to bytes
        clear_text_bytes = clear_text.encode('utf-8')
        # Convert the hashed password to bytes
        hash_pwd_bytes = hash_pwd.encode('utf-8')
        # Verify the password
        return bcrypt.checkpw(clear_text_bytes, hash_pwd_bytes)

# main module entry point 
# for testing purposes and/or generate a hash to be stored 
if __name__ == "__main__":
    # value to be tested for License password hashing and verification
    # plain_text = "GatestorLicensePwd"

    # value to be tested for superuser password hashing and verification
    plain_text = "GatestorSP7K"

    # create an instance of the HashPasswords class
    hasher = HashPasswords()
    # hash the plain text password
    hashed_password = hasher.hash_password(plain_text)
    print(f"Plain text: {plain_text}, Hashed password: {hashed_password}" )
    # now verify the hash
    if hasher.verify_password(plain_text, hashed_password):
        print("Password verification successful.")
    else:
        print("Passwords do not match")


