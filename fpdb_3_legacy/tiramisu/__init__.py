"""Tiramisu: an optional launcher that says which fpdb opens, and on which data (#1356).

After the portable launcher prototype of Beezus Fuffoon. fpdb never needs it: nothing
outside this package imports it.

* :mod:`.installs` -- what a folder holds, read from its files, never by running it;
* :mod:`.profiles` -- disposable test profiles, and the check that two do not meet;
* :mod:`.launch` -- how a copy is started, and what became of it;
* :mod:`.settings` -- the launcher's own choices, apart from every fpdb profile;
* :mod:`.window` -- the window over the four above, the only one that needs Qt.

Nothing here may import ``Configuration``: it fixes the data folder of the process that
imports it, and creates it.
"""
