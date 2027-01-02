"""Runs the CAN decode-table generator over the spec.

Same no-shell pattern as ../cpp/can_lib.bzl: the action runs the py_binary
directly, so it needs no bash and builds on Windows.
"""

def _can_table_impl(ctx):
    out = ctx.actions.declare_file(ctx.attr.out)
    args = ctx.actions.args()
    args.add("--out", out)
    args.add_all(ctx.files.spec)
    ctx.actions.run(
        executable = ctx.executable._generator,
        arguments = [args],
        inputs = ctx.files.spec,
        outputs = [out],
        mnemonic = "CanTableGen",
        progress_message = "Generating the CAN decode table from spec",
    )

    # The table is also a runfile: a py_test's data takes a target's
    # runfiles, not its outputs.
    return [DefaultInfo(files = depset([out]), runfiles = ctx.runfiles(files = [out]))]

can_table = rule(
    implementation = _can_table_impl,
    doc = "JSON decode table of every message in the CAN spec: bit layout, scale, offset, unit, enum and bitfield names.",
    attrs = {
        "out": attr.string(mandatory = True),
        "spec": attr.label(mandatory = True, allow_files = [".textproto"]),
        "_generator": attr.label(
            default = "//lib/codegen/can_table:gen_can_table",
            executable = True,
            cfg = "exec",
        ),
    },
)
