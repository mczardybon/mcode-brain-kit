#!/usr/bin/env ruby
# Regenerates the human-only Markdown projection from YAML in this vault.
require "date"
require "fileutils"
require "pathname"
require "yaml"

ROOT = File.expand_path("..", __dir__)
OUTPUT = File.join(ROOT, "projections")
NOTICE = <<~TEXT
  > [!warning]
  > **Human-only generated projection.** YAML is the source of truth.
  > Agents using the `second-brain` skill must ignore this file and read or edit YAML only.
  > This file may be stale until projections are explicitly synchronized in the Second-Brain evolution workspace.

TEXT

def scalar_strings(value, output = [])
  case value
  when Hash
    value.each_value { |child| scalar_strings(child, output) }
  when Array
    value.each { |child| scalar_strings(child, output) }
  when String
    output << value
  end
  output
end

def evidence_ids(data)
  (Array(data["sources"]) + Array(data["claims"]).flat_map { |claim| Array(claim["evidence"]) }).uniq
end

def wiki_link(path, title)
  label = title.to_s.gsub(/[\[\]|\r\n]/, " ")
  "[[#{path.sub(/\.md\z/, "")}|#{label}]]"
end

def link_section(heading, ids, entries, self_id = nil)
  links = ids.uniq.reject { |id| id == self_id }.map do |id|
    entry = entries.fetch(id)
    wiki_link("projections/#{entry.fetch("path").sub(/\.yaml\z/, ".md")}", entry.fetch("title"))
  end
  links.empty? ? "" : "## #{heading}\n\n#{links.map { |link| "- #{link}" }.join("\n")}\n\n"
end

yaml_paths = Dir[File.join(ROOT, "**", "*.yaml")].reject do |path|
  relative = Pathname.new(path).relative_path_from(Pathname.new(ROOT)).to_s
  relative.start_with?(".write-lock/", "projections/")
end

documents = yaml_paths.sort.each_with_object({}) do |path, result|
  relative = Pathname.new(path).relative_path_from(Pathname.new(ROOT)).to_s
  text = File.read(path)
  result[relative] = [YAML.safe_load(text) || {}, text]
end
index = documents.fetch("index.yaml").first
entries = {}
records = {}
(index.fetch("knowledge", []) + index.fetch("sources", [])).each do |entry|
  id = entry.fetch("id")
  raise "Duplicate indexed ID: #{id}" if entries.key?(id)
  data = documents.fetch(entry.fetch("path")).first
  raise "Index ID mismatch: #{id}" unless data["id"] == id
  entries[id] = entry
  records[id] = data
end

referenced_by = Hash.new { |hash, id| hash[id] = [] }
related_from = Hash.new { |hash, id| hash[id] = [] }
records.each do |id, data|
  [[referenced_by, evidence_ids(data)], [related_from, Array(data["related"])]].each do |reverse, ids|
    ids.each do |target|
      raise "Unresolved record link #{target} in #{id}" unless entries.key?(target)
      reverse[target] << id unless target == id
    end
  end
end
source_ids = index.fetch("sources", []).map { |entry| entry.fetch("id") }

# Render and validate links before replacing the existing generated views.
rendered = {}
documents.each do |relative, (data, text)|
  id = data["id"]
  title = data["title"] || relative
  summary = data["summary"] || data["description"] || "Generated view of #{relative}."
  body = +"# #{title}\n\n#{NOTICE}"
  body << "#{summary}\n\n"
  if relative == "index.yaml"
    %w[knowledge sources].each do |group|
      body << link_section(group.capitalize, index.fetch(group, []).map { |entry| entry.fetch("id") }, entries)
    end
  elsif entries.key?(id) && entries[id]["path"] == relative
    body << link_section("Related topics", Array(data["related"]) + related_from[id], entries, id)
    body << link_section("Evidence", evidence_ids(data), entries, id)
    body << link_section("Referenced by", referenced_by[id], entries, id)
    if source_ids.include?(id)
      captures = source_ids.select { |other| records[other]["uri"] == data["uri"] }
      body << link_section("Other captures of this source", captures, entries, id) if data["uri"]
      if data["uri"].to_s.match?(%r{\Ahttps?://})
        body << "## Original source\n\n[Open original source](<#{data["uri"]}>)\n\n"
      end
      snapshot = data.dig("capture", "snapshot_path")
      if snapshot
        path = Pathname.new(snapshot)
        unless path.relative? && path.cleanpath.to_s == snapshot && snapshot.start_with?("sources/raw/") &&
               File.file?(File.join(ROOT, snapshot))
          raise "Missing or invalid snapshot #{snapshot} in #{id}"
        end
        target = snapshot.end_with?(".yaml") ? "projections/#{snapshot.sub(/\.yaml\z/, ".md")}" : snapshot
        body << "## Raw clipping\n\n#{wiki_link(target, "Open captured source")}\n\n"
      end
    end
  else
    ids = scalar_strings(data).select { |value| entries.key?(value) }
    body << link_section("Mentioned records", ids, entries, id)
  end
  body << "## YAML record\n\n```yaml\n#{text.rstrip}\n```\n"
  rendered[relative.sub(/\.yaml\z/, ".md")] = body
end

manifest = <<~MARKDOWN
  # Second Brain projections

  #{NOTICE}
  This directory mirrors every YAML file in the vault except write-lock metadata.
  Use it for human browsing and Obsidian graph navigation only.

  - Canonical records: YAML in the vault
  - Generator: `tools/sync-projections.rb`
  - Synchronization: explicit user request only, from this evolution workspace

  ## Start here

  - [[projections/index|Knowledge and source index]]
  - [[projections/usage|How to use the Second Brain]]

  #{link_section("Knowledge", index.fetch("knowledge", []).map { |entry| entry.fetch("id") }, entries)}
MARKDOWN
rendered["README.md"] = manifest
FileUtils.rm_rf(OUTPUT)
rendered.each do |relative, body|
  path = File.join(OUTPUT, relative)
  FileUtils.mkdir_p(File.dirname(path))
  File.write(path, body)
end
puts "Generated #{yaml_paths.length} Markdown projections in #{OUTPUT}"
