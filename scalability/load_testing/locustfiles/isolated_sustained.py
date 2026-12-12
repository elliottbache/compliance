from locust import FastHttpUser

# Don't forget error handling!!!

# validate DB name
# validate DB table counts

# get business size
# define test type (sustained/peak/burst)
# calculate target total RPS from business size (total_rps)
# instantiate total profile (all 7 configurations) for sustained isolated, business size


class IndividualSustainedUser(FastHttpUser):
    pass

    # perform load testing
    """syntax: @tag('tag1', 'tag2')
    @task
    def task2(self):
        pass"""


# check stabilization -> if not stabilized by certain timeout, raise.  Use greenlets
# read in-memory stats -> Question To Self (QTS): will there be many different monitors?  Should we move to another module?
"""syntax:
import gevent
from locust import events
from locust.runners import STATE_STOPPING, STATE_STOPPED, STATE_CLEANUP, MasterRunner, LocalRunner

def checker(environment):
    while not environment.runner.state in [STATE_STOPPING, STATE_STOPPED, STATE_CLEANUP]:
        time.sleep(1)
        if environment.runner.stats.total.fail_ratio > 0.2:
            print(f"fail ratio was {environment.runner.stats.total.fail_ratio}, quitting")
            environment.runner.quit()
            return


@events.init.add_listener
def on_locust_init(environment, **_kwargs):
    # dont run this on workers, we only care about the aggregated numbers
    if isinstance(environment.runner, MasterRunner) or isinstance(environment.runner, LocalRunner):
        gevent.spawn(checker, environment)

Useful events (not sure if I'll use them yet):
cpu_warning
test_stop
usage_monitor
user_error
"""
# calculate metrics
# compare metrics to targets


# validate against targets with event hook
"""syntax: @events.test_stop.add_listener
def _validate_results(environment, **kwargs):
    print("A new test is ending")"""
# create results file
"""syntax: @events.test_stop.add_listener
def _write_results(environment, **kwargs):
    print("A new test is ending")"""


print("here")
