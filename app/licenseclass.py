"""
This module defines the LicenseClass model, and the Options class.
The LicenseClass model represents a license class with client name, demo indicator,
demo expiration date, and the Options dictionary. 
The LicenseClass model is used to manage and validate license information in the application.
Attributes:
- machine id: A string representing the unique machine ID associated with the license.
- nic_mac_address: A string representing the unique MAC address of the Network Interface Card (NIC)
    The machine ID and NIC MAC address are used to uniquely identify the machine on 
    which the license is installed.
- name: A string representing the name of the client associated with the license.
- isDemo: Indicates if client is using a demo license or an active license.
- expiration_date: A string representing the date when the demo period expires.
- options: A dictionary containing the features for the license class, 
            where the key is a string representing the feature name and 
            the value is an instance of the Options class.
- checksum: A string representing a required checksum for the license data, 
  generated based on the license data to ensure data integrity and can be verified when needed.
"""

import sys
import json
import psutil
import datetime
import time
import hashlib
import machineid
from typing import Dict, Optional
import logging
from enum import Enum
from pydantic import BaseModel, Field, ConfigDict, RootModel

from .returnvalue import ReturnValue, ErrorCodes

LICENSE_FILE = "./app/data/license.json"

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
    logging.FileHandler("licensing.log"),      # Log to a file
        logging.StreamHandler(sys.stdout)   # Log to stdout
    ]
)

logger = logging.getLogger(__name__)
logger.info("License class module loaded successfully.")

def get_machineID() -> str:
    return machineid.id()

def get_nic_mac_address() -> str:
    from getmac import get_mac_address as gma
    return gma()

class Capacity(str, Enum):
    """Enum for capacity options."""
    TB_100 = "100TB"
    TB_200 = "200TB"
    TB_300 = "300TB"
    TB_400 = "400TB"
    TB_500 = "500TB"
    TB_600 = "600TB"
    UNLIMITED = "Unlimited"

class StorageMode(str, Enum):
    """Enum for storage mode options."""
    ISCSI = "iSCSI"
    FC_SAN = "FC SAN"
    NAS = "NAS"
    ALL = "ALL"

class Clustering(str, Enum):
    """Enum for clustering options."""
    DISABLED = "Disabled"
    ACTIVE_ACTIVE = "Active/Active"
    ENABLED = "Enabled"

class Enabled(str, Enum):
    """Enabled/Disabled"""
    ENABLED = "Enabled"
    DISABLED = "Disabled"

class Replication(str, Enum):
    """Enum for replication options """
    DISABLED = "Disabled"
    ASYNC = "Async"
    SYNC = "Sync"

class Omnibus(str, Enum):
    DISABLED = "Disabled"
    TRANSPARENT = "Transparent"

class Options(BaseModel):
    """Represents all the options for a license class."""
    capacity: Capacity = Capacity.TB_100
    storage_mode: StorageMode = StorageMode.FC_SAN
    clustering: Clustering = Clustering.DISABLED    
    cache: Enabled = Enabled.DISABLED
    replication: Replication = Replication.DISABLED
    tiering: Enabled = Enabled.DISABLED 
    encryption: Enabled = Enabled.DISABLED  
    clones: Enabled = Enabled.DISABLED   
    snapshot: Enabled = Enabled.DISABLED  
    compression: Enabled = Enabled.DISABLED
    thin_provisioning: Enabled = Enabled.DISABLED
    omnibus: Omnibus = Omnibus.DISABLED  
   
class Properties(BaseModel):
    machine_id: str = Field(default_factory = get_machineID,
                            description="The unique machine ID associated with the license."
                            )
    nic_mac_address: str = Field(default_factory = get_nic_mac_address,
                        description="The unique MAC address of Network Interface Card." 
                )
    name: str = Field(default = None,
                        min_length=3,
                        max_length=30,
                        description="Company Name"
    )
    is_demo: bool = Field(default = True,
                description="Indicates whether the license is a demo license or active."
                )
    expiration_date: Optional[str] = Field(default = None,
                                 description="The date when the license expires.(ISO format timestamp)"
                                 )
    options: Options

class License(BaseModel):
    """
    Represents a license class with a client name, is demo flag, expiration
    and a list of options
    The checksum is generated based on the license data to ensure data integrity.
    """
    model_config = ConfigDict(
        use_enum_values=True,
        extra='allow'
    )
    properties: Optional[Properties] = None

    @classmethod
    def write_license(cls, name: str, is_demo: bool, expiration_date: Optional[str], options: Options) -> ReturnValue:
        """
        Creates a License object with the provided parameters.
        Generates a checksum for the license data to ensure integrity.
        """
        properties = Properties(
            name=name,
            is_demo=is_demo,
            expiration_date=expiration_date,
            options=options
        )
        license = cls(properties=properties)
        # generate checksum
        license_string = license.properties.model_dump_json(indent=4)
        checksum = hashlib.sha256(license_string.encode('utf-8')).hexdigest()
        license_with_checksum = cls(properties=properties, checksum=checksum)
        # Write to file
        try:
            with open(LICENSE_FILE, 'w', encoding="utf-8") as file:
                file.write(license_with_checksum.model_dump_json(indent=4))
                logging.info(f"License written to file: {LICENSE_FILE}")
                result = ReturnValue(result = ErrorCodes.SUCCESS, message = "License saved successfully.", data = license_with_checksum.dict())
        except Exception as e:
            logging.error(f"Error writing license to file: {LICENSE_FILE}, error: {e}")
            result = ReturnValue(result = ErrorCodes.SUCCESS, message = "License saved successfully.", data = None)
            logging.info(result.message)
        return result

    @classmethod
    def read_license(cls) ->ReturnValue:
        """
        Reads the license file
        Returns an error if file not found or if there is an error reading the file.
        Otherwise returns success and the license data.
        The data is returned as a dictionary containing the license information
        Only if read is succesful
        """
        try:
            with open(LICENSE_FILE, 'r') as file:
                license_data = json.load(file)
                logging.info(f"License read from file: {LICENSE_FILE}")
                ret_value = ReturnValue(result = ErrorCodes.SUCCESS, message = "License read successfully", data = license_data)
                cls.properties = Properties(**license_data.get("properties", {}))
                cls.checksum = license_data.get("checksum")
        except FileNotFoundError:
            logging.error(f"File {LICENSE_FILE} not found. Returning New license.")
            ret_value = ReturnValue(result = ErrorCodes.FILE_NOT_FOUND, message = f"File {LICENSE_FILE} not found", data = None)
        except Exception as e:
            logging.error(f"Error reading license from file: {LICENSE_FILE}, error: {e}")
            ret_value = ReturnValue(result = ErrorCodes.FILE_READ_ERROR, message = f"Error reading license from file: {LICENSE_FILE}, error: {e}", data = None)
        return ret_value
    
    @classmethod
    def verify_license(cls) -> ReturnValue:
        """
        Verifies the license by checking the checksum and expiration date.
        Returns an error if the checksum is invalid or machine_id or nic_mac_address is invalid.
        Otherwise returns success and the license data.
        """
        # generate checksum
        license_string = cls.properties.model_dump_json(indent=4)
        new_checksum = hashlib.sha256(license_string.encode('utf-8')).hexdigest()
        # 2. check license integrity (checksum)
        file_checksum = cls.checksum
        if new_checksum != file_checksum:
            logging.error("Invalid checksum. License data may be corrupted.")
            return ReturnValue(result = ErrorCodes.INVALID_LICENSE, message = "Invalid checksum. License data may be corrupted.", data = None)
        if cls.properties.machine_id != get_machineID():
            logging.error("Machine ID mismatch. License may be invalid.")
            return ReturnValue(result = ErrorCodes.INVALID_LICENSE, message = "Machine ID mismatch. License may be invalid.", data = None)
        if cls.properties.nic_mac_address != get_nic_mac_address():
            logging.error("NIC MAC address mismatch. License may be invalid.")
            return ReturnValue(result = ErrorCodes.INVALID_LICENSE, message = "NIC MAC address mismatch. License may be invalid.", data = None)
        # license is valid
        result = ReturnValue(result = ErrorCodes.SUCCESS, message = "License is valid.", data = cls.properties.dict())
        logging.info(result.message)
        return result

    @classmethod
    def check_expiration(cls) -> ReturnValue:
        """
        Checks if the license has expired.
        Returns an error if the license has expired.    
        Otherwise returns success and the number of days remaining until expiration.
        """
        if cls.properties.is_demo and cls.properties.expiration_date:
            current_date = datetime.datetime.now()
            expiration_date = datetime.datetime.fromisoformat(cls.properties.expiration_date)

            days_remaining = (expiration_date - current_date).days
            if days_remaining <= 0:
                logging.error("License has expired.")
                return ReturnValue(result = ErrorCodes.LICENSE_EXPIRED, message = "License has expired.", data = None)
            else:
                logging.info(f"License is valid. Days remaining until expiration: {days_remaining}")
                return ReturnValue(result = ErrorCodes.SUCCESS, message = f"License is valid. Days remaining until expiration: {days_remaining}", data = days_remaining)

        else:
            logging.info(f"License is valid. Account is active.")
            return ReturnValue(result = ErrorCodes.SUCCESS, message = "License is valid. Account is active.", data = None)
    @classmethod
    def get_license(cls) -> ReturnValue:
        """
        Reads the license.json file and returns a License object.
        Returns different errors if file not found, invalid checksum or license expired.
        otherwise returns success and the License object.
        """
        result = cls.read_license()
        if result.result != ErrorCodes.SUCCESS:
            return result
        license_data = result.data
        result = cls.verify_license()
        if result.result != ErrorCodes.SUCCESS:
            return result
        result = cls.check_expiration()
        result.data = license_data
        logging.info(result)
        return result   
 
    @classmethod
    def check_license_option(cls, option: str) -> ReturnValue:
        """
        1.  call get_license_options to read license file, check integrity and 
            expiration.
        2.  returns valid option data
        """
        #1 . call get_license_options to read license file, check integrity and expiration
        result = cls.get_license()
        if (result.result != ErrorCodes.SUCCESS):
            logging.error(f"Error getting license options: {result.message}")
            return result
        # 2. return valid option data
        options = result.data['properties']['options']
        option_value = options.get(option)
        if option_value is None:
            logging.error(f"Option {option} not found in license options.")
            return ReturnValue(result = ErrorCodes.INVALID_LICENSE, message = f"Option {option} not found in license options.", data = None)
        logging.info(f"Option {option} retrieved successfully: {option_value}")
        return ReturnValue(result = ErrorCodes.SUCCESS, message = f"Option {option} retrieved successfully.", data = option_value) 


if __name__ == "__main__":
    # test write_license
    mgr = License()
    options=Options(
        capacity=Capacity.TB_200,
        storage_mode=StorageMode.NAS,
        clustering=Clustering.ENABLED,
        cache=Enabled.ENABLED,
        replication=Replication.ASYNC,
        tiering=Enabled.ENABLED,
        encryption=Enabled.ENABLED,
        clones=Enabled.ENABLED,
        snapshot=Enabled.ENABLED,
        compression=Enabled.ENABLED,
        thin_provisioning=Enabled.ENABLED,
        omnibus=Omnibus.TRANSPARENT
    )

    result = mgr.write_license(name='ACME Inc.',is_demo=True, expiration_date = "2026-07-17", options=options)
    print(result.result)

    result = mgr.check_license_option('storage_mode')
    print(result.data)

