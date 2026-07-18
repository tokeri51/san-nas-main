# Feature Forgot password
### This file describes the changes/additions to the app to implement
### a workflow to perform Forgot password

#### List of changes and additions
1. handle email address to users in JSON file
    1. Modify Register user to add user's email field
    2. Modify Edit Users to include user's email field
2. Add Forgot Password link in Login.html template
3. Add Post endpoint to enter username
4. Check if username exists in backend code
5. If found generate a JWT token with an expiration duration(10-30 minutes)
6. Store the token in file
7. Send an email to the user containing a link with this unique token as a query parameter
8. Create endpoint in the backend to handle user clicking on the link from the email
9. Validate password and store the hashed value in the file
10. Display Login page
