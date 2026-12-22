# OpsDB data registration agent

import argparse
import os
import time
import queue
from pathlib import Path

import xxhash

from ocs import ocs_agent, site_config
import fystplan.lib.interact_opsdb as db
from fystplan.lib.interact_opsdb import register_raw_fits_files as register_files


class OpsDBRegistrationAgent():

    def __init__(self, agent, detector_data_path=None, book_path=None, detector_data_host_path=None, book_host_path=None):

        '''
        detector_data_path: relative path to detector data
        book_path: relative path to L0 books
        detector_data_host_path: absolute path to detector data directory on the host machine
        book_host_path: absolute path to L0 book directory on the host machine
        '''

        self.agent = agent
        self.log = agent.log

        self.detector_data_path = detector_data_path
        self.book_path = book_path
        self.detector_data_host_path = detector_data_host_path
        self.book_host_path = book_host_path

        self.obs_unit = None
        self.obs_unit_name = None
        self.executed_obs_unit_id = None
        self.source_location_id = None
        self.date = None
        self.sess_id = None

        self.api_client = None
        self.write_client = None

        self.source_location_id = None
        self.filelist = None

        self.job_queue = queue.Queue()

    @ocs_agent.param('sess_id', default='', type=str)
    def check_for_book(self, session, params):
        """
        Check that the L0 book for this observing session exists

        L0 book names follow the convention level0_{rfsoc_sess_id}.h5

        """

        # get rfsoc sess id passed in to function
        sess_id = params['sess_id']

        # define book title that this function will look for
        book_title = "level0_" + sess_id + ".h5"
        print(f"Looking for book {book_title} in {self.book_path} ...")

        # define book verfication file name that this function will look for
        book_verification_file_passed = "level0_" + sess_id + "_h5_passed.txt"
        book_verification_file_failed = "level0_" + sess_id + "_h5_failed.txt"
        # print(f"Looking for verification file {book_verification_file} in {self.book_path}")

        # define directory to check for book
        directory = Path(self.book_path)

        # check book_path until book exists
        # added timeout condition to avoid infinite loop if problem with bookbinder agent
        timeout = 3600 #seconds
        start_time = time.time() #get start time of loop
        while True:

            current_time = time.time() #get current time

            match = list(directory.glob(book_title)) #look for book_title in book_path

            # if a match is found, end the loop
            if match:
                print(f"Found book: {match[0]}")
                break
            
            # if the timeout is exceeded, return False with a message
            elif current_time - start_time > timeout:
                return False, f"Timeout: Book {book_title} not found in {self.book_path} after {timeout} seconds."

            # otherwise, check again after 1 second
            else:
                time.sleep(1)

        timeout = 3600 #seconds
        start_time = time.time() #get start time of loop

        # check for verification file
        while True:
            verification_passed = list(directory.glob(book_verification_file_passed))
            verification_failed = list(directory.glob(book_verification_file_failed))

            if verification_passed:
                print(f"Found verification file: {verification_passed[0]}")
                return True, "Book found and verified."
            elif verification_failed:
                print(f"Found verification file: {verification_failed[0]}")
                return False, "Book found but verification failed."
            else:
                current_time = time.time()
                if current_time - start_time > timeout:
                    return False, f"Timeout: Verification file not found for book {book_title} after {timeout} seconds."
                time.sleep(1) # wait for 1 second before checking again

        return True, "Book and verification file found."

    @ocs_agent.param('date', default='', type=str)
    @ocs_agent.param('sess_id', default='', type=str)
    def build_filelist(self, session, params):
        '''
        Build a list of all files to be registered with OpsDB, including RFSoC data files and L0 book files.

        ops_reg.build_filelist(date={date string}, sess_id={rfsoc session id string})

        Example usage:
        ops_reg.build_filelist(date='20261118', sess_id='1795035102')
        '''

        self.date = params['date']
        self.sess_id = params['sess_id']

        #empty array for files
        filelist = []

        # grab raw RFSoC data files

        # define detector data directory based on date and session id
        detector_data_dir = Path(self.detector_data_path + "/" + self.date + "/" + self.sess_id)

        # get a list of all files in the detector data directory and its subdirectories
        detector_files = [p for p in detector_data_dir.rglob('*') if p.is_file()]

        # only list path string for each file (instead of Path object)
        # and replace container path with host path
        for i in range(len(detector_files)):
            detector_files[i] = str(detector_files[i])
            # detector_files[i] = detector_files[i].replace(self.detector_data_path, self.detector_data_host_path)

        # add detector data files to filelist
        filelist.extend(detector_files)

        # grab bookbound files

        # define book directory based on book_path
        book_dir = Path(self.book_path)

        # define book title based on session id
        book_title = "level0_" + self.sess_id + ".h5"

        # get a list of all book files in the book directory that match the book title
        book_files = list(book_dir.glob(book_title))

        # only list path string for each file (instead of Path object)
        # and replace container path with host path
        for i in range(len(book_files)):
            book_files[i] = str(book_files[i])
            # book_files[i] = book_files[i].replace(self.book_path, self.book_host_path)

        # add book files to filelist
        filelist.extend(book_files)

        print(filelist)

        return True, filelist

    @ocs_agent.param('obs_unit_name', default='', type=str)
    def get_instrument_module_config_id(self, session, params):
        """
        Retrieve the instrument module configuration ID from the ObsUnit.
        """
        self.obs_unit_name = params['obs_unit_name']

        self.api_client = db.get_api_client()

        # retrieve instrument module configurations from the obs_unit_name
        obs_unit_dot_dict = db.get_obs_unit_from_name(name=self.obs_unit_name, api_client=self.api_client)
        obs_unit = db.to_dict(obs_unit_dot_dict)
        # print(obs_unit)

        # retrieve instrument module config id from the obs_unit
        instr_module_configuration = obs_unit.get("primary_instrument_module_configuration", {}).get("id", None)

        return True, instr_module_configuration

    @ocs_agent.param('obs_unit_name', default='', type=str)
    @ocs_agent.param('file', default='', type=str)
    def build_file_data_dict(self, session, params):
        """
        Build a dictionary of file data for each file in the filelist.
        This function is a placeholder and should be implemented to retrieve
        the necessary information for each file to be registered with OpsDB.
        """
        self.obs_unit_name = params['obs_unit_name']
        file = params['file']

        # use pathlib to get file information
        name = Path(file).name
        path = str(Path(file).parent)
        file_type = Path(file).suffix.lstrip(".")
        size = Path(file).stat().st_size

        # compute xxHash64 checksum (matches xxh64sum used by data-transfer downstream)
        digest = xxhash.xxh64()
        with open(file, "rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                digest.update(chunk)
        checksum = digest.hexdigest()

        success, config_id = self.get_instrument_module_config_id(session, {'obs_unit_name': self.obs_unit_name})
        if not success:
            return False, f"Could not retrieve instrument module config ID: {config_id}"

        # replace container paths with host paths for detector data and book files
        if path.startswith(self.detector_data_path):
            path = path.replace(self.detector_data_path, self.detector_data_host_path)
        elif path.startswith(self.book_path):
            path = path.replace(self.book_path, self.book_host_path)

        # build individual file dictionary according to schema
        file_data = {
            "name": name,
            "relative_path": path,  
            "file_type": file_type, 
            "size" : size,
            "checksum": checksum,
            "instrument_module_configuration_id": config_id,
        }

        return True, file_data

    def get_opsdb_connection(self, session, params=None):
        """
        Check if the OpsDB API client is connected and authenticated.
        """
        # retrieve the API client from fyst-scheduler configs
        self.api_client = db.get_api_client()
        self.write_client = db.get_api_client(personal=True)

        try:
            check_api = db.check_api_client(api_client=self.api_client)
            check_write_api = db.check_api_client(api_client=self.write_client)
            return True, "OpsDB connection successful."
        except Exception as e:
            return False, f"OpsDB connection error: {str(e)}"


    @ocs_agent.param('obs_unit_name', default='', type=str)
    @ocs_agent.param('executed_obs_unit_id', default='', type=str)
    @ocs_agent.param('source_location_id', default=None, type=int)
    @ocs_agent.param('date', default='', type=str)
    @ocs_agent.param('sess_id', default='', type=str)
    def build_bulk_data(self, session, params):
        """
        Build the bulk data dictionary for registering files with OpsDB.
        """
        self.obs_unit_name = params['obs_unit_name']
        self.executed_obs_unit_id = params['executed_obs_unit_id']
        self.source_location_id = params['source_location_id']
        self.date = params['date']
        self.sess_id = params['sess_id']

        # retrieve the API client from fyst-scheduler configs
        self.api_client = db.get_api_client()
        self.write_client = db.get_api_client(personal=True)

        # empty array for the file data list
        file_data_list = []

        # build the filelist using the provided date and session id
        success, filelist = self.build_filelist(None, {'date': self.date, 'sess_id': self.sess_id})
        if not success:
            return False, f"Error building filelist: {filelist}"

        for f in filelist:
            success, file_data = self.build_file_data_dict(None, {'file': f, 'obs_unit_name': self.obs_unit_name})
            if not success:
                return False, f"Error building file data for file {f}: {file_data}"
            file_data_list.append(file_data)

        bulk_data = {
            "executed_obs_unit_id": self.executed_obs_unit_id,
            "source_location_id": self.source_location_id,
            "files": file_data_list,
        }

        return True, bulk_data

    @ocs_agent.param('bulk_data', default={}, type=dict)
    def register_files_with_opsdb(self, session, params):
        """
        Register the files with OpsDB by passing in the bulk data dictionary.

        The /obs/raw-data-files/bulk endpoint requires the service account token,
        not a personal token. fystplan's register_raw_fits_files() internally calls
        check_api_client(write=True), which rejects the service client. We bypass
        that wrapper and use the service client's requests.Session directly.
        """
        # get api client - service token is required by this endpoint
        self.api_client = db.get_api_client()

        # get bulk_data from params
        bulk_data = params['bulk_data']

        # POST directly via the underlying session to bypass fystplan's write-guard,
        # which incorrectly directs all writes to the personal token.
        try:
            url = f"{self.api_client.base_url}/obs/raw-data-files/bulk"
            response = self.api_client.session.post(
                url,
                json=bulk_data,
                timeout=self.api_client.timeout,
            )
            if response.status_code == 409:
                # Files already registered (duplicate guard). Per OpsDB docs,
                # treat as success on retry rather than a fatal error.
                self.log.warn(f"Files already registered (409): {response.json().get('detail', '')}")
                return True, "Files already registered with OpsDB (duplicate)."
            response.raise_for_status()
        except Exception as e:
            detail = ""
            if hasattr(e, "response") and e.response is not None:
                try:
                    detail = " — " + str(e.response.json())
                except Exception:
                    detail = " — " + e.response.text
            return False, f"Error registering files with OpsDB: {str(e)}{detail}"

        return True, "Registered files with OpsDB successfully."

    @ocs_agent.param('obs_unit_name', default='', type=str)
    @ocs_agent.param('executed_obs_unit_id', default='', type=str)
    @ocs_agent.param('source_location_id', default=None, type=int)
    @ocs_agent.param('date', default='', type=str)
    @ocs_agent.param('sess_id', default='', type=str)
    def full_data_process(self, session, params):
        '''
        Run check_for_book, then build_filelist, then build_bulk_data, then register_files_with_opsdb for each queue item
        '''

        self.obs_unit_name = params['obs_unit_name']
        self.executed_obs_unit_id = params['executed_obs_unit_id']
        self.source_location_id = params['source_location_id']
        self.date = params['date']
        self.sess_id = params['sess_id']

        # check that bound L0 book exists
        self.log.info(f"Checking for book with session id {self.sess_id}...")
        success, message = self.check_for_book(session, {'sess_id': self.sess_id})
        if not success:
            return False, message
        self.log.info(f"Found book with session id {self.sess_id}.")

        # build file list with L0 book h5 files and RFSoC data g3 files
        self.log.info(f"Building file list to be registered...")
        success, filelist = self.build_filelist(session, {'date': self.date, 'sess_id': self.sess_id})
        if not success:
            return False, f"Error building filelist: {filelist}"
        self.log.info(f"File list built.")

        # build bulk data dictionary to be passed to register_files_with_opsdb
        self.log.info("Building bulk data for OpsDB registration...")
        success, bulk_data = self.build_bulk_data(session, {
            'obs_unit_name': self.obs_unit_name,
            'executed_obs_unit_id': self.executed_obs_unit_id,
            'source_location_id': self.source_location_id,
            'date': self.date,
            'sess_id': self.sess_id
        })
        if not success:
            return False, f"Error building bulk data: {bulk_data}"
        self.log.info("Bulk data built.")

        # register the files with OpsDB
        self.log.info("Registering with OpsDB...")
        success, message = self.register_files_with_opsdb(session, {'bulk_data': bulk_data})
        if not success:
            return False, message

        return True, "Files registered with OpsDB successfully."

    @ocs_agent.param('obs_unit_name', default='', type=str)
    @ocs_agent.param('executed_obs_unit_id', default='', type=str)
    @ocs_agent.param('source_location_id', default=None, type=int)
    @ocs_agent.param('date', default='', type=str)
    @ocs_agent.param('sess_id', default='', type=str)
    def add_to_queue(self, session, params):
        """
        Add current observation for data registration queue.
        Data registration will only occur AFTER the L0 book is created.
        """
        job_packet = dict(params)
        self.job_queue.put(job_packet)
        return True, f"Job session {job_packet['sess_id']} successfully queued"

    def run_register_queue(self, session, params):
        '''
        Run the full_data_process on each item in the queue
        '''

        session.set_status('running')
        self.log.info('Data registration started')
        #
        while session.status == 'running':
            try:
                job = self.job_queue.get(timeout=1.0)
                self.log.info(f"Processing job: {job}")
                success, message = self.full_data_process(session, job)
                if not success:
                    self.log.error(f"Error processing job {job}: {message}")
                else:
                    self.log.info(f"Successfully processed job {job}: {message}")
            except queue.Empty:
                continue

    def stop_process(self, session, params):
        session.set_status('stopping')
        return True, "Requesting processing loop to stop."

            
def make_parser(parser=None):
    if parser is None:
        parser = argparse.ArgumentParser()

    pgroup = parser.add_argument_group('Agent Options')
    pgroup.add_argument('--mode', type=str, choices=['idle', 'queue'], default='idle',
                        help="Starting action for the agent.")
    pgroup.add_argument('--detector-data-path', type=str,
                        help="Relative path to the detector data directory, as mounted in the container.")
    pgroup.add_argument('--book-path', type=str,
                        help="Relative path to the L0 book directory, as mounted in the container.")
    pgroup.add_argument('--detector-data-host-path', type=str,
                        help="Absolute path to the detector data directory on the host machine.")
    pgroup.add_argument('--book-host-path', type=str,
                        help="Absolute path to the L0 book directory on the host machine.")

    return parser

def main(args=None):

    parser = make_parser()

    args = site_config.parse_args(agent_class='OpsDBRegistrationAgent', parser=parser, args=args)

    # init_params = False
    # if args.mode == 'idle':
    #     init_params = {'start_queue': False}
    # elif args.mode == 'queue':
    #     init_params = {'start_queue': True}

    agent, runner = ocs_agent.init_site_agent(args)
    opsdb_registration = OpsDBRegistrationAgent(agent, args.detector_data_path, args.book_path, 
                                                args.detector_data_host_path, args.book_host_path)

    agent.register_task('check_for_book', opsdb_registration.check_for_book)
    agent.register_task('build_filelist', opsdb_registration.build_filelist)
    agent.register_task('get_instrument_module_config_id', opsdb_registration.get_instrument_module_config_id)
    agent.register_task('build_file_data_dict', opsdb_registration.build_file_data_dict)
    agent.register_task('get_opsdb_connection', opsdb_registration.get_opsdb_connection)
    agent.register_task('build_bulk_data', opsdb_registration.build_bulk_data)
    agent.register_task('register_files_with_opsdb', opsdb_registration.register_files_with_opsdb)
    agent.register_task('full_data_process', opsdb_registration.full_data_process)
    agent.register_task('add_to_queue', opsdb_registration.add_to_queue)
    agent.register_process('run_register_queue', opsdb_registration.run_register_queue, opsdb_registration.stop_process)
    agent.register_task('stop_process', opsdb_registration.stop_process)

    runner.run(agent, auto_reconnect=True)


if __name__ == '__main__':
    main()