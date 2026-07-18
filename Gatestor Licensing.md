# Feature Gatestor Licensing implementation
This file describes the changes/additions to the SAN-NAS application to implement and enforce the Gatestor license options

### List of features
* Expiration date for Demo or proof of concept accounts
    - if is demo flag is set to Yes then the expiration date is checked against current date and reportsan error if license is expired.
* machine ID used to prevent moving a valid license from one server to another
* nic mac address used to prevent moving the license from one server to another
* List of options
    1. Capacity
        - 100TB
        - 200TB
        - 300TB
        - 400TB
        - 500TB
        - 600TB
        - Unlimited
    2. Storage Mode
        - FC SAN
        - iSCSI
        - NAS
        - ALL
    3. Clustering
        - Disabled
        - Active/Active
        - Enabled
    4. Cache Extension with SSDx
        - Disabled
        - Enabled
    5. Tiering
        - Disabled
        - Enabled
    6. Replication
        - Disabled
        - Async
        - Sync
    7. Snapshots
        - Disabled
        - Enabled
    8. Volume Clones
        - Disabled
        - Enabled
    9. Encryption
        - Disabled
        - Enabled
    10. Thin Provisioning
        - Disabled
        - Enabled
    11. Dedupe/Compression
        - Disabled
        - Enabled
    12. Omnibus
        - Disabled
        - Transparent
        - Non Transparent

### Changes to the main application 
    - New Entry points
        - @app.get("/license/install")
            Entry point to either create and configure a new lincense file or modify an existing one.
            It request an special password, License Password.
        - @app.post("/license/validate")
            Validates the password entered and displays the license form
        - @app.get("/license/edit_license")
            Displays the License Form and allows user input
        - @app.post('/license/save')
            Saves the data from the form to license.json file
        - @app.post('/license/options')
            Displays the list of Options and values
        - @app.get("/license/check_option/{option_name}")
            Retrieves the value of a given option. Just for testing purposes

    To see all the entry points in the application:
        [text](http://127.0.0.1:8000/docs)

    New Class License implementation file : licenseclass.py
    New Class ReturnVaule and ErrorCodes implementation file returnvalue.py
    New Class HashPasswords implementation file: hash_passwords.py
    New File license.json :
    ```json
    {
    "properties": {
        "machine_id": "9a602be5dd434f119530e1adbaace848",
        "nic_mac_address": "08:00:27:6d:9f:96",
        "name": "Gadgets and Things",
        "is_demo": false,
        "expiration_date": null,
        "options": {
            "capacity": "400TB",
            "storage_mode": "NAS",
            "clustering": "Disabled",
            "cache": "Disabled",
            "replication": "Disabled",
            "tiering": "Disabled",
            "encryption": "Disabled",
            "clones": "Disabled",
            "snapshot": "Enabled",
            "compression": "Disabled",
            "thin_provisioning": "Disabled",
            "omnibus": "Disabled"
        }
    },
    "checksum": "fb969f9cf0e0b0271869f8eb49286425abafad11de9490c3710cc92dacb9593d"
}
```
