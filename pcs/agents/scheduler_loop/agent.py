import argparse
import os
import subprocess
import sys
import time

from ocs import ocs_agent, site_config


class SchedulerLoopAgent():

    def __init__(self, agent, params):

        self.agent = agent
        self.log = agent.log

        self.proc = None

    def run_scheduler_loop(self, session, params):
        """run_scheduler_loop()

        **Process** - Run the scheduler loop.

        Spawns scheduler_loop as a subprocess so that its signal handler
        (signal.signal) runs in a real main thread rather than an OCS/Twisted
        worker thread, where signal.signal raises ValueError.
        """

        if params is None:
            params = {}

        self.log.info("Starting scheduler loop subprocess")
        session.set_status('running')

        self.proc = subprocess.Popen(
            [sys.executable, '-m', 'fystplan.scheduling.scheduler_loop'],
        )

        self.log.info(f"Scheduler loop running as PID {self.proc.pid}")

        # Block until the subprocess exits or stop_scheduler_loop kills it.
        returncode = self.proc.wait()
        self.proc = None

        if returncode == 0:
            return True, 'Scheduler loop exited cleanly.'
        else:
            return False, f'Scheduler loop exited with code {returncode}.'

    def stop_scheduler_loop(self, session, params):
        """stop_scheduler_loop()

        **Process** - Stop the scheduler loop.

        """
        self.log.info("Stopping scheduler loop")

        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.log.warn("Scheduler loop did not stop cleanly; killing.")
                self.proc.kill()
            self.proc = None
            return True, 'Scheduler loop stopped.'

        return False, 'Scheduler loop not running.'

def make_parser(parser=None):
    if parser is None:
        parser = argparse.ArgumentParser()

    pgroup = parser.add_argument_group('Agent Options')
    pgroup.add_argument('--mode', type=str, choices=['idle', 'loop'],
                        help="Starting action for the agent.")

    return parser

def main(args=None):

    parser = make_parser()

    args = site_config.parse_args(agent_class='Scheduler_Loop_Agent', parser=parser, args=args)

    init_params = False
    # if args.mode == 'idle':
    #     init_params = {'auto_loop': False}
    # elif args.mode == 'loop':
    #     init_params = {'auto_loop': True}

    agent, runner = ocs_agent.init_site_agent(args)
    scheduler_loop = SchedulerLoopAgent(agent, init_params)

    agent.register_process('run_scheduler_loop', scheduler_loop.run_scheduler_loop, scheduler_loop.stop_scheduler_loop, startup=init_params)

    runner.run(agent, auto_reconnect=True)


if __name__ == '__main__':
    main()