.DEFAULT_GOAL := help

COMPOSE ?= docker compose
RUN := $(COMPOSE) run --rm -T
BOBSIM_SHA = $(shell git -C bobsim rev-parse HEAD)
# With no .git of its own, git would answer with the BobSim commit.
BOBLIB_SHA = $(if $(wildcard bobsim/external/BobLib/.git),$(shell git -C bobsim/external/BobLib rev-parse HEAD))
STUDY_WORKERS ?=
ARGS ?=
V ?=
STUDY_OUT = $(S)$(if $(V),--$(V))
STUDY_TEMPLATE := tools/study_template

GIT_LF := git -c core.autocrlf=false -c core.longpaths=true

.PHONY: help init build shell test smoke unit bobsim car four-post-acceptance new-study study stale bump-bobsim clean

help:
	@echo "make init                  Get submodules and build the image"
	@echo "make build                 Rebuild the image"
	@echo "make shell                 Open a shell in the container"
	@echo "make test                  Run make smoke, then make unit"
	@echo "make smoke                 Check that BobSim loads //vehicle"
	@echo "make unit                  Run tests/, then check that bobsim/ is clean"
	@echo "make bobsim T=<target>     Run a BobSim make target on BobSim's own car"
	@echo "make car T=<target>        Run a BobSim target on //vehicle into out/car/<target>/"
	@echo "                           VEHICLE=out/<name>/vehicle.yml runs a candidate copy instead"
	@echo "make private-tire          Write a car copy with the .tir file in vehicle/private/"
	@echo "                           make car and study variants use it. TIRE=synthetic stops that"
	@echo "make four-post-acceptance  Check the FourPost outputs of make car (T=<target>)"
	@echo "make new-study S=<name>    Copy the study template to studies/<name>/"
	@echo "make study S=<name>        Run a study, update its record, and say if the answer changed"
	@echo "make stale [S=<name>]      Show what changed since a study ran (no S: every study)"
	@echo "make bump-bobsim REF=<ref> Move the BobSim pin"
	@echo "make fmu                   Build the identified Orion FMU (fetches pinned exporter)"
	@echo "make fmu-lite              Build the Lite FMU, the same car with a faster suspension solution"
	@echo "make fmu-lite-download     Get the ready-made Lite FMU of this car, with no build"
	@echo "make fmu-compare           Drive both FMUs with the same commands and compare them"
	@echo "make fmu-source            Fetch the pinned BobLib exporter into out/fmu/"
	@echo "make clean                 Delete out/"

init:
	$(GIT_LF) -C .. submodule update --init --recursive simulation/bobsim
	git -C bobsim config core.autocrlf false
	git -C bobsim config core.longpaths true
	git -C bobsim submodule foreach --recursive 'git config core.autocrlf false && git config core.longpaths true'
	$(COMPOSE) build
	@changes="$$(git -C bobsim status --short)"; test -z "$$changes" || { \
		echo "bobsim/ has local changes, so make car and make fmu will refuse it:"; echo "$$changes"; \
		echo "If they are not yours, the old pin left them. Run 'git submodule deinit -f bobsim', then 'make init'."; \
		echo "The first command deletes uncommitted work in bobsim/."; }

build:
	$(COMPOSE) build

shell:
	$(COMPOSE) run --rm sim bash


test: smoke unit

smoke:
	$(RUN) sim python tools/check_vehicle.py

PYTEST_ARGS = pytest -q -ra -p no:cacheprovider tests beamng/tests
PYTEST = python -m $(PYTEST_ARGS)
# COVERAGE=1 (CI sets it) runs a failed test one more time
# (docs/testing.md#flaky-tests), and also writes out/coverage.md when coverage.py's
# wheel is in out/wheels. It only reports: the tests' result is the exit
# status either way. A report from an earlier run is deleted first, and a
# new one appears only whole, so CI never shows a stale or partial one.
COVERAGE ?=
ifeq ($(COVERAGE),1)
UNIT_RUN = \
  rm -f out/coverage.md out/coverage.md.tmp; \
  if uv pip install -q --offline --no-index --find-links out/wheels coverage pytest-rerunfailures; then \
    rm -rf out/coverage; \
    python -m coverage run --rcfile=.coveragerc -m $(PYTEST_ARGS) --reruns 1 -raR; status=$$?; \
    { python -m coverage combine --rcfile=.coveragerc -q \
      && python -m coverage report --rcfile=.coveragerc --format=markdown > out/coverage.md.tmp \
      && mv out/coverage.md.tmp out/coverage.md; } \
      || { rm -f out/coverage.md.tmp; echo "coverage.py could not write a report"; }; \
    exit $$status; \
  else \
    echo "out/wheels lacks coverage.py or pytest-rerunfailures, so there is no coverage report and no second try"; \
    $(PYTEST); \
  fi
else
UNIT_RUN = $(PYTEST)
endif

unit:
	$(RUN) -e LHRE_REQUIRE_GIT=$(LHRE_REQUIRE_GIT) sim sh -c '$(UNIT_RUN)'
	@test -z "$$(git -C bobsim status --porcelain --ignore-submodules=none)" || { echo "bobsim/ has local changes after the tests. Tests must not write into BobSim."; git -C bobsim status --short --ignore-submodules=none; exit 1; }

COMMITTED_VEHICLE := ../vehicle/vehicle.yml
PRIVATE_VEHICLE := out/private-tire/vehicle.yml
# A private tire in vehicle/private/ is the default of local runs. A study with no V writes a record that you
# commit, so it keeps the committed car.
TIRE ?= $(if $(wildcard ../vehicle/private/*.tir),private,synthetic)
$(if $(filter-out private synthetic,$(TIRE)),$(error TIRE=$(TIRE) is not private or synthetic))
USE_PRIVATE = $(if $(VEHICLE),,$(filter private,$(TIRE)))
CAR_VEHICLE = $(or $(VEHICLE),$(if $(USE_PRIVATE),$(PRIVATE_VEHICLE)),$(COMMITTED_VEHICLE))
CAR_ENV = $(if $(filter-out $(COMMITTED_VEHICLE),$(CAR_VEHICLE)),-e BOBSIM_VEHICLE=$(CAR_VEHICLE))
STUDY_PRIVATE = $(if $(V),$(filter private,$(TIRE)))
# BobSim resolves a relative path from its own root, so a study needs the full path. The container's shell makes it,
# because Git Bash changes an absolute container path in a docker argument.
STUDY_ENV = $(if $(STUDY_PRIVATE),export BOBSIM_VEHICLE="$$PWD/$(PRIVATE_VEHICLE)" &&)
WRITE_PRIVATE = $(RUN) sim python tools/private_tire.py

.PHONY: private-tire
private-tire:
	$(WRITE_PRIVATE)

car_out = out/car/$(1)$(if $(filter-out $(COMMITTED_VEHICLE),$(CAR_VEHICLE)),--$(patsubst out/%/,%,$(dir $(CAR_VEHICLE))))

# compose sets BOBSIM_VEHICLE to //vehicle for our tools. Emptying it here
# keeps make bobsim on BobSim's own car, as BobSim's docs describe.
bobsim:
	@test -n "$(T)" || { echo "Set T=<bobsim target>. Run 'make bobsim T=help' to list them."; exit 1; }
	$(RUN) -e BOBSIM_VEHICLE= sim make -C bobsim $(T)

# tools/car.py hands BobSim the car and the output folder (BOBSIM_VEHICLE,
# BOBSIM_OUT), and fails a target that writes into bobsim/. The image is
# named here on the host, the only side that can ask docker.
car:
	@test -n "$(T)" || { echo "Set T=<bobsim target>, for example T=standard-eval-four-post."; exit 1; }
	$(if $(USE_PRIVATE),$(WRITE_PRIVATE))
	image=$$($(COMPOSE) config --images sim 2>/dev/null | head -n 1); \
	$(RUN) -e LHRE_IMAGE="$$image" -e LHRE_IMAGE_ID="$$(docker image inspect --format '{{.Id}}' "$$image" 2>/dev/null)" \
		sim python tools/car.py '$(T)' '$(CAR_VEHICLE)' '$(call car_out,$(T))'

four-post-acceptance:
	$(RUN) $(CAR_ENV) sim python tools/four_post_acceptance.py $(call car_out,$(or $(T),standard-eval-four-post))

new-study:
	@echo '$(S)' | grep -Eqx '[a-z0-9]+(-[a-z0-9]+)*' || { echo "Set S=<name>, a kebab-case name such as rear-stabar-rate."; exit 1; }
	@test ! -e studies/$(S) || { echo "studies/$(S) exists. Pick another name, or run make study S=$(S)."; exit 1; }
	mkdir studies/$(S) && cp $(STUDY_TEMPLATE)/*.* studies/$(S)/
	@echo "Made studies/$(S)/. Fill study.yml, run.py and README.md, then run make study S=$(S)."

study:
	@test -n "$(S)" || { echo "Set S=<study name>."; exit 1; }
	@test -f studies/$(S)/run.py || { echo "studies/$(S)/run.py does not exist."; exit 1; }
	@test -z "$(ARGS)" || test -n "$(V)" || { echo "Set V=<variant name> with ARGS."; exit 1; }
	$(if $(STUDY_PRIVATE),$(WRITE_PRIVATE))
	$(RUN) -e STUDY=$(S) -e STUDY_VARIANT=$(V) -e OUT_DIR=out/.staging/$(STUDY_OUT) -e STUDY_WORKERS=$(STUDY_WORKERS) \
		-e BOBSIM_SHA=$(BOBSIM_SHA) -e BOBLIB_SHA=$(BOBLIB_SHA) -e LHRE_SHA=$$(git -C .. rev-parse HEAD 2>/dev/null) -e LHRE_REQUIRE_GIT=$(LHRE_REQUIRE_GIT) \
		-e LHRE_IMAGE_ID=$$(docker image inspect --format '{{.Id}}' $$($(COMPOSE) config --images sim 2>/dev/null) 2>/dev/null) sim \
		sh -c '$(STUDY_ENV) rm -rf out/.staging/$(STUDY_OUT) && python tools/provenance.py studies/$(S)/run.py $(ARGS) && python studies/$(S)/run.py $(ARGS) \
			&& rm -rf out/$(STUDY_OUT) && mv out/.staging/$(STUDY_OUT) out/$(STUDY_OUT) \
			$(if $(V),,&& python tools/readme.py studies/$(S) out/$(S))'

stale:
	$(RUN) sim python tools/invalidation.py stale $(S)

bump-bobsim:
	@test -n "$(REF)" || { echo "Set REF=<BobSim commit, tag or branch>."; exit 1; }
	@test -z "$$(git -C bobsim status --short)" || { echo "bobsim has local changes. Commit or discard them first."; exit 1; }
	git -C bobsim fetch origin
	$(GIT_LF) -C bobsim submodule deinit -f --all
	$(GIT_LF) -C bobsim checkout --detach $(REF)
	$(GIT_LF) -C bobsim submodule update --init --recursive
	git -C bobsim submodule foreach --recursive 'git config core.autocrlf false && git config core.longpaths true'
	@echo "Pinned BobSim at $$(git -C bobsim rev-parse --short HEAD). Run 'make build test', then commit simulation/bobsim."

clean:
	rm -rf out

.PHONY: check-vehicle
check-vehicle:
	$(RUN) sim python tools/bundle.py check $(if $(BUNDLE),--bundle $(BUNDLE)) $(if $(VEHICLE),--vehicle $(VEHICLE)) $(if $(BASE),--base $(BASE))

FMU_BOBLIB_SHA := 9568ab8b695d087307cc00e3fdf9fe345ef9d5fe
FMU_SOURCE := out/fmu/boblib-source

.PHONY: fmu-source fmu fmu-lite fmu-lite-download fmu-lite-ready fmu-compare fmu-ready-compare
fmu-source:
	@test -d $(FMU_SOURCE)/.git || $(GIT_LF) clone https://github.com/BobDyn/BobLib.git $(FMU_SOURCE)
	@test -z "$$(git -C $(FMU_SOURCE) status --porcelain)" || { echo "FMU source checkout has local changes"; exit 1; }
	@git -C $(FMU_SOURCE) cat-file -e $(FMU_BOBLIB_SHA) 2>/dev/null || git -C $(FMU_SOURCE) fetch origin $(FMU_BOBLIB_SHA)
	git -C $(FMU_SOURCE) config core.autocrlf false
	git -C $(FMU_SOURCE) config core.longpaths true
	$(GIT_LF) -C $(FMU_SOURCE) checkout --detach $(FMU_BOBLIB_SHA)

fmu: fmu-source
	$(RUN) sim python tools/build_fmu.py --source $(FMU_SOURCE)

fmu-lite: fmu-source
	$(RUN) sim python tools/build_fmu.py --source $(FMU_SOURCE) --vehicle lite

# The FMU that CI shares: the same car with no tire numbers in the file.
fmu-lite-ready: fmu-source
	$(RUN) sim python tools/build_fmu.py --source $(FMU_SOURCE) --vehicle lite --ready

fmu-lite-download:
	python3 tools/ready_fmu.py download

fmu-ready-compare:
	$(RUN) sim python tools/compare_fmu.py --ready out/fmu-lite-ready/OrionFMI.fmu $(ARGS)

fmu-compare:
	$(RUN) sim python tools/compare_fmu.py $(ARGS)
